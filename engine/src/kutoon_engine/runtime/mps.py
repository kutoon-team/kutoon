"""Process-wide serialization of PyTorch MPS work.

Two threads encoding MPS work at the same time can segfault PyTorch (observed
in node-comics). Every PyTorch call that touches the `mps` device, including
tensor transfers and model unloading, must run inside `mps_section`.
MLX (Hy-MT2) runs on its own queue and does NOT take this lock.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from kutoon_engine.runtime import timing

_MPS_LOCK = threading.RLock()


@contextmanager
def mps_section(stage: str) -> Iterator[None]:
    """Hold the global MPS lock; time spent waiting is recorded as lock wait for `stage`."""
    start = time.perf_counter()
    _MPS_LOCK.acquire()
    timing.add_lock_wait(stage, time.perf_counter() - start)
    try:
        yield
    finally:
        _MPS_LOCK.release()
