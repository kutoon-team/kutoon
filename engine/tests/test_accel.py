"""The GPU (DirectML) is used when the runtime has it, never when turned off."""

from __future__ import annotations

import onnxruntime as ort

from kutoon_engine.runtime import accel


def test_gpu_first_when_available_and_cpu_otherwise(monkeypatch) -> None:
    monkeypatch.setattr(ort, "get_available_providers", lambda: ["DmlExecutionProvider", "CPUExecutionProvider"])
    assert accel.onnx_providers() == ["DmlExecutionProvider", "CPUExecutionProvider"]
    assert accel.device_name(accel.onnx_providers()) == "dml"
    options = accel.session_options(accel.onnx_providers())
    assert options.enable_mem_pattern is False
    monkeypatch.setenv(accel.GPU_ENV, "0")
    assert accel.onnx_providers() == ["CPUExecutionProvider"]
    monkeypatch.delenv(accel.GPU_ENV)
    monkeypatch.setattr(ort, "get_available_providers", lambda: ["CPUExecutionProvider"])
    assert accel.onnx_providers() == ["CPUExecutionProvider"] and accel.device_name(["CPUExecutionProvider"]) == "cpu"
