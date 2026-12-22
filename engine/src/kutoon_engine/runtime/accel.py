"""Which ONNX Runtime execution providers run a model: the GPU through DirectML on Windows
(onnxruntime-directml: any DirectX 12 card, no CUDA to install), else the CPU.

Measured on the Windows test PC (GTX 1650, 2026-12-22): the bubble detector 320 → 83 ms per tile
with identical detections. LaMa is not run on it yet: one of its MatMuls (the Fourier unit's
5-D product) is refused by DirectML. `COMIC_ENGINE_GPU=0` keeps everything on the CPU.
"""

from __future__ import annotations

import os

GPU_ENV = "COMIC_ENGINE_GPU"
DML = "DmlExecutionProvider"
CPU = "CPUExecutionProvider"


def onnx_providers() -> list[str]:
    """The providers to try in order (the GPU first when there is one)."""
    import onnxruntime as ort

    if os.environ.get(GPU_ENV, "1").strip() == "0":
        return [CPU]
    return [p for p in (DML,) if p in ort.get_available_providers()] + [CPU]


def session_options(providers: list[str]):
    """Session options suited to the providers (DirectML wants no memory pattern, sequential runs)."""
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.log_severity_level = 3
    if DML in providers:
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    return options


def device_name(providers: list[str]) -> str:
    return "dml" if providers and providers[0] == DML else "cpu"
