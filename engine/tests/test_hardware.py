from kutoon_engine.runtime.hardware import Gpu, Hardware, detect, recommend


def _hw(os, memory, gpu=None):
    return Hardware(os=os, arch="x", cpu="c", memory_gb=memory, gpu=gpu)


def test_tiers_follow_memory_and_gpu() -> None:
    m4 = lambda gb: _hw("macos", gb, Gpu("Apple M4", gb, "apple"))  # noqa: E731
    assert recommend(m4(36)).tier == "high" and recommend(m4(36)).local_redraw
    assert recommend(m4(16)).tier == "standard" and recommend(m4(16)).local_draft
    assert recommend(m4(8)).tier == "light" and not recommend(m4(8)).local_draft
    assert recommend(m4(36)).draft_model == "hy-mt3-7b-q8" and recommend(m4(16)).draft_model == "hy-mt3-7b-q4"
    assert recommend(m4(8)).draft_model is None
    rtx = lambda vram, ram=32: _hw("windows", ram, Gpu("RTX", vram, "nvidia"))  # noqa: E731
    assert recommend(rtx(12)).tier == "high"
    assert recommend(rtx(8)).tier == "standard" and not recommend(rtx(8)).local_redraw
    assert recommend(rtx(4)).tier == "light"
    assert recommend(_hw("windows", 16)).tier == "light"
    assert all(r for r in recommend(_hw("windows", 16)).reasons)


def test_detect_runs_here() -> None:
    hw = detect()
    assert hw.memory_gb > 0 and hw.os in ("macos", "windows")


def test_hardware_endpoint(client, auth) -> None:
    body = client.get("/system/hardware", headers=auth).json()
    assert body["tier"] in ("high", "standard", "light") and body["reasons"]
