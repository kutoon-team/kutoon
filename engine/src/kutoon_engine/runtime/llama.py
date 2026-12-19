"""llama.cpp's llama-server: the local runtime for GGUF models on Windows (M5 P1).

One pinned llama.cpp build, checksummed, picked by the GPU: CUDA for NVIDIA (the build the driver
supports), Vulkan for other GPUs, Metal on the Mac (docs/windows-backends.md). A model runs in its
own llama-server process for the duration of a job, then stops so its video memory is returned.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

#: llama.cpp build used everywhere (same binaries on every machine), with release digests.
LLAMA_BUILD = "b13435"
LLAMA_ASSETS = {
    "cuda-13.5": [
        ("llama-b13435-bin-win-cuda-13.5-x64.zip", "87fbc108d57e6aad439463efa6d1753702eae45fecbca133616247e5b6737dde"),
        ("cudart-llama-bin-win-cuda-13.5-x64.zip", "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba"),
    ],
    "cuda-12.4": [
        ("llama-b13435-bin-win-cuda-12.4-x64.zip", "e40bfae9707afcbc0fb2568e51aa475be055bee84f2c80c09da86b1fc11c59a5"),
        ("cudart-llama-bin-win-cuda-12.4-x64.zip", "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6"),
    ],
    "vulkan": [
        ("llama-b13435-bin-win-vulkan-x64.zip", "3944d9c22ea564b768eff65086dd701686912b9d4c4f88306dff6fe9c35fffc4")
    ],
    "cpu": [("llama-b13435-bin-win-cpu-x64.zip", "370cb8d2d0c1735a5fb83eec6d4a6916f39566b9fbb864baee9f0d409b47189c")],
    "macos": [
        ("llama-b13435-bin-macos-arm64.tar.gz", "b8fc9481304339d3cc5f65765c15a586ac23685a889e7f1c0d72a2e3218240b4")
    ],
}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

Progress = Callable[[int, int], None]  # (bytes done, bytes total) of the current archive


class LlamaError(RuntimeError):
    """llama.cpp could not be installed or started; the message is for the user (Chinese)."""


def driver_cuda_version() -> tuple[int, int] | None:
    """Highest CUDA version the NVIDIA driver supports ("CUDA Version: 13.0" in nvidia-smi)."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        out = subprocess.run([exe], capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", out)
    return (int(match[1]), int(match[2])) if match else None


@functools.cache
def backend() -> str:
    """CUDA for NVIDIA (the build the driver supports), Vulkan for other GPUs, Metal on the Mac."""
    if sys.platform == "darwin":
        return "macos"
    cuda = driver_cuda_version()
    if cuda is None:
        return "vulkan"
    return "cuda-13.5" if cuda >= (13, 5) else "cuda-12.4" if cuda >= (12, 4) else "vulkan"


def exe_name() -> str:
    return "llama-server.exe" if sys.platform == "win32" else "llama-server"


def installed(root: Path, which: str | None = None) -> Path | None:
    """llama-server's path when this build is unpacked under `root`, else None."""
    folder = root / f"llama-{LLAMA_BUILD}-{which or backend()}"
    return next(folder.rglob(exe_name()), None) if folder.is_dir() else None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, target: Path, progress: Progress | None) -> None:
    part = target.with_name(target.name + ".part")
    with urllib.request.urlopen(url, timeout=60) as response, part.open("wb") as fh:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        while chunk := response.read(1 << 20):
            fh.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    part.replace(target)


def release_page() -> str:
    return f"https://github.com/ggml-org/llama.cpp/releases/tag/{LLAMA_BUILD}"


def unpack(archive: Path, root: Path, which: str) -> None:
    """Unpacks one release archive of this build into its folder under `root`."""
    folder = root / f"llama-{LLAMA_BUILD}-{which}"
    folder.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(folder)
    else:
        with tarfile.open(archive) as t:
            t.extractall(folder, filter="data")
    (folder / f".{archive.name}").touch()  # which archives are in (the CUDA runtime is a second one)
    found = next(folder.rglob(exe_name()), None)
    if found is None:
        return
    if sys.platform != "win32":
        found.chmod(0o755)
    # The CUDA runtime DLLs come in a separate archive: put them next to llama-server.exe.
    for dll in folder.rglob("*.dll"):
        if dll.parent != found.parent and not (found.parent / dll.name).exists():
            shutil.copy2(dll, found.parent / dll.name)


def has_part(root: Path, which: str, archive_name: str) -> bool:
    return (root / f"llama-{LLAMA_BUILD}-{which}" / f".{archive_name}").exists()


def version(exe: Path) -> str | None:
    """The build of a llama-server ("b13435"), from `--version`."""
    try:
        out = subprocess.run(
            [str(exe), "--version"], capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW
        )
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"version:\s*(\d+)", out.stdout + out.stderr)
    return f"b{match[1]}" if match else None


def ensure(root: Path, which: str | None = None, progress: Progress | None = None) -> Path:
    """Downloads (once), verifies and unpacks the pinned build; returns llama-server's path."""
    which = which or backend()
    found = installed(root, which)
    if found:
        return found
    folder = root / f"llama-{LLAMA_BUILD}-{which}"
    folder.mkdir(parents=True, exist_ok=True)
    for name, sha in LLAMA_ASSETS[which]:
        archive = root / name
        if not archive.is_file() or _sha256(archive) != sha:
            url = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_BUILD}/{name}"
            try:
                _download(url, archive, progress)
            except (urllib.error.URLError, OSError) as exc:
                raise LlamaError(f"下载 llama.cpp 失败：{exc}。请检查网络后重试") from exc
            if _sha256(archive) != sha:
                archive.unlink()
                raise LlamaError(f"{name} 校验失败（下载不完整或被篡改），请重试")
        unpack(archive, root, which)
        archive.unlink()  # unpacked: the archive is not needed any more
    found = next(folder.rglob(exe_name()), None)
    if found is None:
        raise LlamaError(f"llama.cpp 安装不完整：{folder} 里没有 {exe_name()}")
    return found


def devices(exe: Path) -> list[str]:
    """The GPUs llama.cpp can use here (empty: CPU only)."""
    try:
        out = subprocess.run(
            [str(exe), "--list-devices"], capture_output=True, text=True, timeout=60, creationflags=_NO_WINDOW
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"<错误：{exc}>"]
    return [
        line.strip() for line in (out.stdout + out.stderr).splitlines() if re.match(r"\s+\S+: ", line) and "MiB" in line
    ]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LlamaServer:
    """One llama-server process serving one model on a private loopback port.

    `model` is a GGUF path (with `mmproj` for a vision model) or, for benchmarks, a Hugging Face
    name that llama-server downloads itself (`-hf repo:quant`). Layers go on the GPU as far as the
    free video memory allows (llama.cpp's own fitting).
    """

    def __init__(
        self,
        exe: Path,
        model: str | Path,
        *,
        mmproj: Path | None = None,
        log_file: Path | None = None,
        context: int = 8192,
        ready_timeout: float = 300,
        port: int | None = None,
    ) -> None:
        self.exe, self.model, self.mmproj, self.context = exe, model, mmproj, context
        self.ready_timeout = ready_timeout
        self.port = port or _free_port()
        self.log_file = log_file
        self.proc: subprocess.Popen | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _args(self) -> list[str]:
        args = [str(self.exe)]
        if isinstance(self.model, Path):
            args += ["-m", str(self.model)]
            if self.mmproj is not None:
                args += ["--mmproj", str(self.mmproj)]
        else:
            args += ["-hf", self.model]
        args += ["--host", "127.0.0.1", "--port", str(self.port), "-c", str(self.context)]
        return [*args, "--jinja", "--no-webui"]

    def __enter__(self) -> LlamaServer:
        out = self.log_file.open("w", encoding="utf-8") if self.log_file else subprocess.DEVNULL
        self.proc = subprocess.Popen(self._args(), stdout=out, stderr=subprocess.STDOUT, creationflags=_NO_WINDOW)
        deadline = time.monotonic() + self.ready_timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise LlamaError(f"llama-server 启动失败（退出代码 {self.proc.returncode}）" + self._tail())
            try:
                with urllib.request.urlopen(self.url + "/health", timeout=2) as response:
                    if response.status == 200:
                        log.info("llama-server ready on %s (%s)", self.url, self.model)
                        return self
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.5)
        self.__exit__(None, None, None)
        raise LlamaError("llama-server 没有按时就绪")

    def __exit__(self, *exc) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def _tail(self) -> str:
        if not self.log_file or not self.log_file.is_file():
            return ""
        lines = self.log_file.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        return "：" + lines[-1][:200] if lines else ""

    def chat(self, content, max_tokens: int, timeout: float = 600, **sampling) -> tuple[str, dict]:
        """(answer, llama.cpp timings) for one user message (text, or OpenAI content parts)."""
        body = {
            "messages": [{"role": "user", "content": content}],
            "max_tokens": max_tokens,
            "stream": False,
            **sampling,
        }
        request = urllib.request.Request(
            self.url + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read())
        return data["choices"][0]["message"]["content"] or "", data.get("timings") or {}
