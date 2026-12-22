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
