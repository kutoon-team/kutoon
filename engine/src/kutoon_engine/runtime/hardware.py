"""What this computer can run locally, and the tier recommended to the user (M5 hardware tiers).

The user picks the tier (高性能 / 标准 / 轻量) in Settings; this only detects and recommends:
- macOS: Apple Silicon unified memory decides (MLX runs the local draft and the redraw on it);
- Windows: an NVIDIA GPU's memory decides (CUDA), system memory otherwise.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass

import psutil

GB = 1024**3


@dataclass(frozen=True)
class Gpu:
    name: str
    memory_gb: float
    kind: str  # "apple" (unified memory) | "nvidia" | "other"


@dataclass(frozen=True)
class Hardware:
    os: str  # "macos" | "windows"
    arch: str
    cpu: str
    memory_gb: float
    gpu: Gpu | None


def _mac_chip() -> str:
    try:
        return subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return platform.processor()


def _windows_cpu() -> str:
    """The marketing name ("AMD Ryzen 7 3700X 8-Core Processor"), not platform's family code."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
    except OSError:
        return platform.processor() or platform.machine()


def _nvidia() -> Gpu | None:
    """The largest NVIDIA GPU, from nvidia-smi (installed with the driver)."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    gpus = []
    for line in out.splitlines():
        name, _, mib = line.rpartition(",")
        try:
            gpus.append(Gpu(name=name.strip(), memory_gb=round(float(mib) / 1024, 1), kind="nvidia"))
        except ValueError:
            continue
    return max(gpus, key=lambda g: g.memory_gb, default=None)


def detect() -> Hardware:
    memory = round(psutil.virtual_memory().total / GB, 1)
    if sys.platform == "darwin":
        chip = _mac_chip()
        apple = platform.machine() == "arm64"
        gpu = Gpu(name=chip, memory_gb=memory, kind="apple") if apple else None
        return Hardware(os="macos", arch=platform.machine(), cpu=chip, memory_gb=memory, gpu=gpu)
    return Hardware(
        os="windows" if sys.platform == "win32" else sys.platform,
        arch=platform.machine(),
        cpu=_windows_cpu() if sys.platform == "win32" else platform.processor() or platform.machine(),
        memory_gb=memory,
        gpu=_nvidia(),
    )


@dataclass(frozen=True)
class Recommendation:
    tier: str  # "high" | "standard" | "light"
    reasons: tuple[str, ...]
    local_draft: bool  # the local translation model (else DeepSeek translates directly)
    local_redraw: bool  # the generative redraw on this computer (else LaMa / Nano Banana)

    @property
    def draft_model(self) -> str | None:
        """The local draft component to install (Hy-MT3-7B: Q8 on the high tier, Q4 on standard)."""
        if not self.local_draft:
            return None
        return "hy-mt3-7b-q8" if self.tier == "high" else "hy-mt3-7b-q4"


def recommend(hw: Hardware) -> Recommendation:
    """The tier for `hw`, with the reasons shown to the user (Chinese)."""
    gpu = hw.gpu
    if gpu is not None and gpu.kind == "apple":
        if hw.memory_gb >= 30:
            return Recommendation(
                "high", (f"{gpu.name}，{hw.memory_gb:.0f}GB 统一内存：本地初译和生成式重画都能流畅运行",), True, True
            )
        if hw.memory_gb >= 15:
            return Recommendation(
                "standard",
                (f"{gpu.name}，{hw.memory_gb:.0f}GB 统一内存：本地初译可用；生成式重画会占用较多内存，建议按需开启",),
                True,
                False,
            )
        return Recommendation(
            "light",
            (f"{hw.memory_gb:.0f}GB 内存：初译交给 DeepSeek，复杂画面去字建议用 Nano Banana",),
            False,
            False,
        )
    if gpu is not None and gpu.kind == "nvidia":
        if gpu.memory_gb >= 11.5 and hw.memory_gb >= 30:
            return Recommendation(
                "high", (f"{gpu.name}（{gpu.memory_gb:.0f}GB 显存）：本地初译和生成式重画都能用显卡加速",), True, True
            )
        if gpu.memory_gb >= 5.5:
            return Recommendation(
                "standard",
                (
                    f"{gpu.name}（{gpu.memory_gb:.0f}GB 显存）：本地初译和去字可用显卡加速；"
                    "生成式重画显存不足，改用 LaMa 或 Nano Banana",
                ),
                True,
                False,
            )
    reason = "没有检测到可用的独立显卡" if gpu is None or gpu.kind != "nvidia" else f"{gpu.name} 显存较小"
    return Recommendation(
        "light",
        (f"{reason}：识别和去字在 CPU 上运行（较慢），初译交给 DeepSeek，生成式重画改用 Nano Banana 或关闭",),
        False,
        False,
    )
