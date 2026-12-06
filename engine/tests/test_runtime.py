import threading
import time

from kutoon_engine.runtime import timing
from kutoon_engine.runtime.mps import mps_section


def test_stage_timing_is_scoped_per_page() -> None:
    with timing.page_timing("p1") as t:
        with timing.stage("detect"):
            time.sleep(0.01)
        with timing.stage("detect"):
            pass
    assert set(t.stages) == {"detect"}
    assert t.stages["detect"] >= 0.01
    assert timing.current() is None


def test_stage_outside_page_is_noop() -> None:
    with timing.stage("detect"):
        pass  # must not raise


def test_mps_section_serializes_and_records_lock_wait() -> None:
    holder_in = threading.Event()
    release = threading.Event()
    active = 0
    max_active = 0
    lock = threading.Lock()

    def holder() -> None:
        nonlocal active, max_active
        with mps_section("inpaint"):
            with lock:
                active += 1
                max_active = max(max_active, active)
            holder_in.set()
            release.wait()
            with lock:
                active -= 1

    t = threading.Thread(target=holder)
    t.start()
    holder_in.wait()
    threading.Timer(0.05, release.set).start()

    with timing.page_timing("p1") as timings, mps_section("ocr"):
        with lock:
            active += 1
            max_active = max(max_active, active)
        with lock:
            active -= 1
    t.join()

    assert max_active == 1
    assert timings.lock_wait["ocr"] >= 0.04


def test_mps_section_is_reentrant() -> None:
    with mps_section("a"), mps_section("b"):
        pass
