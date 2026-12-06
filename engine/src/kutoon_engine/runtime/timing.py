"""Per-page stage timing scoped with contextvars.

Usage:
    with page_timing("vol1/001.png") as timings:
        with stage("detect"):
            ...
    timings.stages  # {"detect": 0.42}

Lock wait time (see `runtime.mps`) is recorded separately so contention on
the shared MPS lock is visible instead of being folded into stage durations.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class PageTimings:
    page: str
    stages: dict[str, float] = field(default_factory=dict)
    lock_wait: dict[str, float] = field(default_factory=dict)


_current: ContextVar[PageTimings | None] = ContextVar("kutoon_engine_page_timings", default=None)


@contextmanager
def page_timing(page: str) -> Iterator[PageTimings]:
    timings = PageTimings(page=page)
    token = _current.set(timings)
    try:
        yield timings
    finally:
        _current.reset(token)


def current() -> PageTimings | None:
    return _current.get()


def _add(bucket: dict[str, float], name: str, seconds: float) -> None:
    bucket[name] = bucket.get(name, 0.0) + seconds


@contextmanager
def stage(name: str) -> Iterator[None]:
    """Time a stage; a no-op outside `page_timing`. Repeated stages accumulate."""
    start = time.perf_counter()
    try:
        yield
    finally:
        timings = _current.get()
        if timings is not None:
            _add(timings.stages, name, time.perf_counter() - start)


def add_lock_wait(name: str, seconds: float) -> None:
    timings = _current.get()
    if timings is not None:
        _add(timings.lock_wait, name, seconds)
