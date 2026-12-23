"""The job running on a chapter can be found again (the editor reopened while it runs)."""

from __future__ import annotations

import threading
import time

from kutoon_engine.runtime.jobs import JobManager


def test_the_running_job_of_a_chapter_is_found_until_it_ends() -> None:
    jobs = JobManager()
    release = threading.Event()
    job = jobs.submit("clean", "/works/a/1", lambda ctx: release.wait(5))
    assert jobs.active("/works/a/1").id == job.id
    assert jobs.active("/works/a/2") is None
    release.set()
    for _ in range(100):
        if jobs.active("/works/a/1") is None:
            break
        time.sleep(0.01)
    assert jobs.active("/works/a/1") is None and jobs.get(job.id).state == "succeeded"
    jobs.shutdown()


def _until_done(jobs: JobManager, job_id: str):
    for _ in range(300):
        status = jobs.get(job_id)
        if status.state in ("succeeded", "failed"):
            return status
        time.sleep(0.01)
    raise AssertionError("job did not end")


def test_a_stopped_job_ends_at_its_next_step_without_saving() -> None:
    jobs = JobManager()
    started, saved = threading.Event(), []

    def body(ctx) -> None:
        for i in range(1000):
            ctx.progress("clean", i, 1000)
            started.set()
            time.sleep(0.005)
        saved.append(True)  # what a job writes at its end

    job = jobs.submit("clean", "/works/a/1", body)
    assert started.wait(2)
    assert jobs.cancel(job.id) is not None
    status = _until_done(jobs, job.id)
    assert status.state == "failed" and status.error.code == "cancelled" and not saved
    assert jobs.active("/works/a/1") is None, "the chapter is free again"

    # Stopped while still waiting behind another job: it never runs.
    hold = threading.Event()
    first = jobs.submit("draft", "/works/a/2", lambda ctx: hold.wait(5))
    ran = []
    second = jobs.submit("clean", "/works/a/3", lambda ctx: ran.append(True))
    jobs.cancel(second.id)
    hold.set()
    assert _until_done(jobs, first.id).state == "succeeded"
    assert _until_done(jobs, second.id).error.code == "cancelled" and not ran
    assert jobs.cancel("nope") is None
    jobs.shutdown()
