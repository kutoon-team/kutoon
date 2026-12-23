"""In-process background jobs with progress that SSE streams can follow.

Heavy ML work runs one job at a time on a single worker thread: the models
share CPU/GPU and memory, so parallel jobs would only slow each other down.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from kutoon_engine.schemas import ErrorBody, ErrorCode, JobState, JobStatus

log = logging.getLogger(__name__)

#: How many finished jobs to remember for late `GET /jobs/{id}` calls.
_HISTORY = 50


class JobBusy(Exception):
    pass


class JobFailure(Exception):
    """Raise from a job body to report a user-facing error code instead of `internal`."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class JobCancelled(JobFailure):
    """Raised at the job's next progress report once the user asked it to stop."""

    def __init__(self) -> None:
        super().__init__(ErrorCode.CANCELLED, "已停止")


@dataclass
class _Job:
    status: JobStatus
    version: int = 0
    changed: threading.Condition = field(default_factory=threading.Condition)
    stop: threading.Event = field(default_factory=threading.Event)


class JobContext:
    """Handed to the job body to report progress."""

    def __init__(self, manager: JobManager, job_id: str) -> None:
        self._manager = manager
        self._id = job_id

    def progress(self, stage: str, done: int = 0, total: int = 0) -> None:
        """Report progress; raises `JobCancelled` when the user stopped the job (jobs save their
        results at the end, so a stopped job leaves the chapter as it was)."""
        self.check()
        self._manager._set(self._id, stage=stage, done=done, total=total)

    def check(self) -> None:
        if self._manager._jobs[self._id].stop.is_set():
            raise JobCancelled


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, _Job] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="engine-job")

    def submit(self, kind: str, path: str, body: Callable[[JobContext], None]) -> JobStatus:
        with self._lock:
            for job in self._jobs.values():
                if job.status.path == path and job.status.state in (JobState.QUEUED, JobState.RUNNING):
                    raise JobBusy(job.status.id)
            job_id = uuid.uuid4().hex[:12]
            status = JobStatus(id=job_id, kind=kind, path=path, state=JobState.QUEUED, stage="queued", done=0, total=0)
            self._jobs[job_id] = _Job(status=status)
            self._order.append(job_id)
            while len(self._order) > _HISTORY:
                old = self._order.pop(0)
                if self._jobs[old].status.state in (JobState.SUCCEEDED, JobState.FAILED):
                    del self._jobs[old]
                else:
                    self._order.insert(0, old)
                    break
        self._pool.submit(self._run, job_id, body)
        return status

    def _run(self, job_id: str, body: Callable[[JobContext], None]) -> None:
        self._set(job_id, state=JobState.RUNNING, stage="start")
        try:
            context = JobContext(self, job_id)
            context.check()  # stopped while still queued
            body(context)
        except JobFailure as exc:
            self._set(job_id, state=JobState.FAILED, error=ErrorBody(code=exc.code, message=exc.message))
        except Exception as exc:  # report, never kill the worker
            log.exception("job %s failed: %s", job_id, type(exc).__name__)
            error = ErrorBody(code=ErrorCode.INTERNAL, message=type(exc).__name__, retryable=True)
            self._set(job_id, state=JobState.FAILED, error=error)
        else:
            self._set(job_id, state=JobState.SUCCEEDED, stage="done")

    def _set(self, job_id: str, **changes: object) -> None:
        job = self._jobs[job_id]
        with job.changed:
            job.status = job.status.model_copy(update=changes)
            job.version += 1
            job.changed.notify_all()

    def cancel(self, job_id: str) -> JobStatus | None:
        """Ask a queued or running job to stop (at its next progress report)."""
        job = self._jobs.get(job_id)
        if job is None:
            return None
        if job.status.state in (JobState.QUEUED, JobState.RUNNING):
            job.stop.set()
            log.info("job %s (%s): stop asked", job_id, job.status.kind)
        return job.status

    def active(self, path: str) -> JobStatus | None:
        """The job queued or running for `path` (a chapter), if any."""
        with self._lock:
            for job in self._jobs.values():
                if job.status.path == path and job.status.state in (JobState.QUEUED, JobState.RUNNING):
                    return job.status
        return None

    def get(self, job_id: str) -> JobStatus | None:
        job = self._jobs.get(job_id)
        return job.status if job else None

    def wait_change(self, job_id: str, seen_version: int, timeout: float) -> tuple[JobStatus, int] | None:
        """Block until the job changes past `seen_version` (or timeout); returns (status, version)."""
        job = self._jobs.get(job_id)
        if job is None:
            return None
        with job.changed:
            job.changed.wait_for(lambda: job.version != seen_version, timeout=timeout)
            return job.status, job.version

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
