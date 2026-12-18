"""Windows benchmark: which OCR, local models and redraw work best on a given PC (M5 P1).

    # on the Mac: pack a reviewed chapter (crops, references, the Mac's drafts and erasures)
    uv run python -m kutoon_engine.eval.windows_bench pack samples/<series>/<chapter>/raw -o bench.zip
    # on Windows (scripts/windows-bench.ps1 does the setup): run every stage, write the report
    uv run python -m kutoon_engine.eval.windows_bench run bench.zip -o results

The pack holds pages of a comic: keep it on your own machines, never in the repository.

Stages (docs/windows-backends.md §八):
- hw:     this computer and the tier recommended for it;
- ocr:    dialogue OCR against the reviewed Korean text (Windows.Media.Ocr, RapidOCR PP-OCRv5,
          PaddleOCR-VL-1.6 on llama-server);
- hand:   hand-drawn SFX read by ko-hand-ocr-vl (GGUF on llama-server) against the polished readings;
- llm:    local draft translation (Hy-MT2-7B Q4/Q8, Hy-MT3-7B) with the app's own prompts: speed,
          video memory, and the outputs next to the Mac's drafts for judging;
- redraw: FLUX.2 Klein 4B with diffusers on CUDA (optional, needs the CUDA torch environment).
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile
from dataclasses import asdict
from pathlib import Path

from PIL import Image

PACK_VERSION = 1

#: GGUF models fetched by llama-server (`-hf repo:quant`), all Apache-2.0.
OCR_VLM = "PaddlePaddle/PaddleOCR-VL-1.6-GGUF"
HAND_VLM = "localdeel/ko-hand-ocr-vl-GGUF:Q8_0"
DRAFT_MODELS = (
    "tencent/Hy-MT2-7B-GGUF:Q4_K_M",
    "tencent/Hy-MT2-7B-GGUF:Q8_0",
    "tencent/Hy-MT3-7B-GGUF:Q4_K_M",
)
STAGES = ("hw", "ocr", "hand", "llm", "redraw")

#: llama.cpp build used for every run (same binaries on every machine), with release digests.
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
#: Regions per stage: enough to rank the candidates, short enough to run in minutes.
MAX_DIALOGUE = 80
MAX_SFX = 60
MAX_DRAFT = 40
MAX_REDRAW = 8


# ---------------------------------------------------------------------------- text metrics


def _norm(text: str) -> str:
    """Compare letters only: spacing, line breaks and ellipsis styles differ between engines."""
    text = unicodedata.normalize("NFC", text or "").replace("…", "...")
    return re.sub(r"[\s.·~\-!?,'\"“”‘’]", "", text)


def _levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    """Character error rate on letters (0 = identical; can exceed 1 for long garbage)."""
    ref, hyp = _norm(reference), _norm(hypothesis)
    return _levenshtein(ref, hyp) / max(1, len(ref))


def _jamo(text: str) -> str:
    return unicodedata.normalize("NFD", _norm(text))


def jamo_similarity(reference: str, hypothesis: str) -> float:
    """1 = same letters; counts a one-letter slip (꾸욱 for 쭈욱) as nearly right."""
    ref, hyp = _jamo(reference), _jamo(hypothesis)
    return 1 - _levenshtein(ref, hyp) / max(1, len(ref), len(hyp))


# ---------------------------------------------------------------------------- pack (Mac)


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.convert("RGB").save(out, "PNG")
    return out.getvalue()


def _redraw_window(box, width: int, height: int) -> tuple[int, int, int, int]:
    from kutoon_engine.inpaint.generative import CONTEXT, MIN_SIDE

    x0, y0, x1, y1 = box
    grow = CONTEXT * max(x1 - x0, y1 - y0)
    side = max(MIN_SIDE, max(x1 - x0, y1 - y0) + 2 * grow)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left = int(max(0, min(width - side, cx - side / 2)))
    top = int(max(0, min(height - side, cy - side / 2)))
    return left, top, int(min(width, left + side)), int(min(height, top + side))


def pack(raw: Path, out: Path) -> dict:
    """Crops and references of a reviewed chapter, in one zip for the Windows machine."""
    from kutoon_engine.glossary.store import GlossaryStore, series_root
    from kutoon_engine.ocr.prep import raw_crop
    from kutoon_engine.review.service import sfx_crop
    from kutoon_engine.review.store import RegionStore
    from kutoon_engine.strip import build_layout
    from kutoon_engine.strip.reader import StripReader
    from kutoon_engine.translate.draft import CONTEXT_REGIONS, build_prompt

    raw = raw.resolve()
    layout = build_layout(raw)
    doc = RegionStore().load(layout)
    reader = StripReader(layout)
    glossary = GlossaryStore().load(series_root(raw))
    clean_dir = Path(layout.root) / ".comic_translate" / "clean"
    manifest: dict = {
        "version": PACK_VERSION,
        "chapter": raw.parent.name,
        "dialogue": [],
        "sfx": [],
        "draft": [],
        "redraw": [],
    }
    regions = doc.regions
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for r in regions:
            text = (r.source_text or "").strip()
            if r.kind.value == "bubble" and text and len(manifest["dialogue"]) < MAX_DIALOGUE:
                crop = raw_crop(reader, r)
                if crop is not None:
                    name = f"ocr/{r.id}.png"
                    z.writestr(name, _png(crop))
                    manifest["dialogue"].append({"id": r.id, "image": name, "reference": text})
            reading = (r.sfx_reading or "").strip()
            if reading and not r.sfx_guessed and len(manifest["sfx"]) < MAX_SFX and (r.text_box or r.bubble_box):
                name = f"sfx/{r.id}.png"
                z.writestr(name, _png(sfx_crop(reader, r)))
                manifest["sfx"].append({"id": r.id, "image": name, "reference": reading, "vision": text})
        dialogue = [r for r in regions if r.kind.value == "bubble" and (r.source_text or "").strip()]
        for i, r in enumerate(dialogue[:MAX_DRAFT]):
            previous = dialogue[max(0, i - CONTEXT_REGIONS) : i]
            manifest["draft"].append(
                {
                    "id": r.id,
                    "source": r.source_text,
                    "prompt": build_prompt(r, previous, glossary),
                    "lines": max(1, r.source_text.count("\n") + 1),
                    "mac_draft": r.draft_text,
                    "final": r.translation,
                }
            )
        for r in regions:
            if len(manifest["redraw"]) >= MAX_REDRAW:
                break
            if r.kind.value != "text" or not (r.text_box and (r.sfx_reading or r.source_text)):
                continue
            window = _redraw_window(r.text_box, layout.width, layout.height)
            x0, y0, x1, y1 = window
            before = reader.crop(y0, y1).crop((x0, 0, x1, y1 - y0))
            name = f"redraw/{r.id}.png"
            z.writestr(name, _png(before))
            entry = {
                "id": r.id,
                "image": name,
                "box": [v - o for v, o in zip(r.text_box, (x0, y0, x0, y0), strict=True)],
            }
            mac = _mac_clean(layout, clean_dir, window)
            if mac is not None:
                entry["mac"] = f"redraw/{r.id}.mac.png"
                z.writestr(entry["mac"], _png(mac))
            manifest["redraw"].append(entry)
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    return {k: len(v) for k, v in manifest.items() if isinstance(v, list)}


def _mac_clean(layout, clean_dir: Path, window) -> Image.Image | None:
    """The Mac's erased pixels for a window (clean/<slice>.png per slice)."""
    x0, y0, x1, y1 = window
    out = Image.new("RGB", (x1 - x0, y1 - y0))
    for s in layout.slices:
        top, bottom = s.offset_y, s.offset_y + s.strip_height
        if bottom <= y0 or top >= y1:
            continue
        path = clean_dir / f"{Path(s.file).stem}.png"
        if not path.is_file():
            return None
        page = Image.open(path).convert("RGB").resize((layout.width, s.strip_height))
        a, b = max(y0, top), min(y1, bottom)
        out.paste(page.crop((x0, a - top, x1, b - top)), (0, a - y0))
    return out


# ---------------------------------------------------------------------------- llama-server


def driver_cuda_version() -> tuple[int, int] | None:
    """Highest CUDA version the NVIDIA driver supports ("CUDA Version: 13.0" in nvidia-smi)."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        out = subprocess.run(
            [exe], capture_output=True, text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", out)
    return (int(match[1]), int(match[2])) if match else None


def llama_backend() -> str:
    """CUDA for NVIDIA (the build the driver supports), Vulkan for other GPUs, Metal on the Mac."""
    if sys.platform == "darwin":
        return "macos"
    cuda = driver_cuda_version()
    if cuda is None:
        return "vulkan"
    return "cuda-13.5" if cuda >= (13, 5) else "cuda-12.4" if cuda >= (12, 4) else "vulkan"


def fetch_llama(dest: Path, backend: str | None = None) -> Path:
    """Downloads (once) and unpacks the pinned llama.cpp build; returns llama-server's path."""
    import hashlib
    import tarfile

    backend = backend or llama_backend()
    folder = dest / f"llama-{LLAMA_BUILD}-{backend}"
    exe_name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    found = next(folder.rglob(exe_name), None) if folder.is_dir() else None
    if found:
        return found
    folder.mkdir(parents=True, exist_ok=True)
    for name, sha in LLAMA_ASSETS[backend]:
        url = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_BUILD}/{name}"
        archive = dest / name
        if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != sha:
            print(f"  下载 {name} …", flush=True)
            with urllib.request.urlopen(url, timeout=60) as response, archive.open("wb") as fh:
                shutil.copyfileobj(response, fh, 1 << 20)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != sha:
                archive.unlink()
                raise RuntimeError(f"{name} 校验失败（下载不完整或被篡改），请重试")
        if name.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                z.extractall(folder)
        else:
            with tarfile.open(archive) as t:
                t.extractall(folder, filter="data")
    found = next(folder.rglob(exe_name), None)
    if found is None:
        raise RuntimeError(f"{folder} 里没有 {exe_name}")
    if sys.platform != "win32":
        found.chmod(0o755)
    # The CUDA runtime DLLs come in a separate archive: put them next to llama-server.exe.
    for dll in folder.rglob("*.dll"):
        if dll.parent != found.parent and not (found.parent / dll.name).exists():
            shutil.copy2(dll, found.parent / dll.name)
    return found


class LlamaServer:
    """One llama-server process with one model (downloaded on first use into the bench cache)."""

    def __init__(self, exe: Path, model: str, log_dir: Path, port: int = 18080, context: int = 8192) -> None:
        self.exe, self.model, self.port, self.context = exe, model, port, context
        self.log = log_dir / (re.sub(r"[^A-Za-z0-9.]+", "_", model) + ".log")
        self.proc: subprocess.Popen | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> LlamaServer:
        args = [str(self.exe), "-hf", self.model, "--host", "127.0.0.1", "--port", str(self.port)]
        # Layers on the GPU: llama.cpp fits them to the free video memory (-ngl auto, --fit on).
        args += ["-c", str(self.context), "--jinja", "--no-webui"]
        self.proc = subprocess.Popen(
            args,
            stdout=self.log.open("w", encoding="utf-8"),
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        print(f"  启动 llama-server：{self.model}（首次会下载模型，日志 {self.log.name}）", flush=True)
        deadline = time.monotonic() + 3600
        last = 0.0
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"llama-server 退出（代码 {self.proc.returncode}），见 {self.log}")
            try:
                with urllib.request.urlopen(self.url + "/health", timeout=2) as r:
                    if r.status == 200:
                        return self
            except (urllib.error.URLError, OSError):
                pass
            if time.monotonic() - last > 30:
                last = time.monotonic()
                tail = self.log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:] or ["…"]
                print(f"    等待中：{tail[0][:120]}", flush=True)
            time.sleep(1)
        raise RuntimeError("llama-server 一小时内没有就绪")

    def __exit__(self, *exc) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def chat(self, content, max_tokens: int, **sampling) -> tuple[str, dict]:
        body = {
            "messages": [{"role": "user", "content": content}],
            "max_tokens": max_tokens,
            "stream": False,
            **sampling,
        }
        request = urllib.request.Request(
            self.url + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=600) as r:
            data = json.loads(r.read())
        return data["choices"][0]["message"]["content"] or "", data.get("timings") or {}


def llama_devices(exe: Path) -> list[str]:
    """The GPUs llama.cpp can use here (empty: CPU only)."""
    try:
        out = subprocess.run(
            [str(exe), "--list-devices"],
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"<错误：{exc}>"]
    text = out.stdout + out.stderr
    return [line.strip() for line in text.splitlines() if re.match(r"\s+\S+: ", line) and "MiB" in line]


def _image_content(png: bytes, prompt: str) -> list[dict]:
    url = "data:image/png;base64," + base64.b64encode(png).decode()
    return [{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": prompt}]


def gpu_memory_used() -> float | None:
    """MiB in use on the first NVIDIA GPU (None without one)."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        return float(out.split()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


# ---------------------------------------------------------------------------- stages (Windows)


def stage_hw() -> dict:
    from kutoon_engine.runtime.hardware import detect, recommend

    hw = detect()
    return {
        "hardware": asdict(hw),
        "recommendation": asdict(recommend(hw)),
        "python": sys.version,
        "platform": platform.platform(),
    }


def _score_ocr(items: list[dict], read) -> dict:
    from kutoon_engine.ocr.text import normalize_line

    rows, total = [], 0.0
    for item in items:
        started = time.perf_counter()
        try:
            text = read(item)
        except Exception as exc:  # one failing crop must not end the comparison
            text = f"<错误：{exc}>"
        total += time.perf_counter() - started
        text = "\n".join(normalize_line(line) for line in text.splitlines())  # as the app stores it
        rows.append(
            {
                "id": item["id"],
                "reference": item["reference"],
                "read": text,
                "cer": round(cer(item["reference"], text), 3),
            }
        )
    exact = sum(r["cer"] == 0 for r in rows)
    mean = sum(min(1.0, r["cer"]) for r in rows) / max(1, len(rows))
    return {"n": len(rows), "exact": exact, "mean_cer": round(mean, 3), "seconds": round(total, 1), "rows": rows}


def stage_ocr(pack_zip: zipfile.ZipFile, manifest: dict, llama: Path | None, logs: Path) -> dict:
    from kutoon_engine.ocr.prep import enhance

    items = manifest["dialogue"]
    image = lambda item: Image.open(io.BytesIO(pack_zip.read(item["image"])))  # noqa: E731
    results: dict = {}

    try:
        from kutoon_engine.ocr import system_recognizer

        recognizer = system_recognizer(("ko",))
        results["system"] = _score_ocr(
            items, lambda it: "\n".join(line.text for line in recognizer.recognize(enhance(image(it))))
        )
        results["system"]["engine"] = recognizer.name
    except Exception as exc:
        results["system"] = {"error": str(exc)}

    try:
        import logging

        import numpy as np
        from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

        logging.getLogger("RapidOCR").setLevel(logging.WARNING)
        # PP-OCRv6 (the default) has no Korean model: the Korean recognizer is PP-OCRv5 mobile.
        v5 = {"ocr_version": OCRVersion.PPOCRV5, "model_type": ModelType.MOBILE}
        params = {f"{part}.{key}": value for part in ("Det", "Rec") for key, value in v5.items()}
        engine = RapidOCR(params={**params, "Rec.lang_type": LangRec.KOREAN})

        def rapid(it):
            out = engine(np.array(enhance(image(it)).convert("RGB")))
            return "\n".join(out.txts or ())

        results["rapidocr"] = _score_ocr(items, rapid)
    except ImportError:
        results["rapidocr"] = {"error": "rapidocr 未安装（脚本会用 --with rapidocr 运行）"}
    except Exception as exc:
        results["rapidocr"] = {"error": str(exc)}

    if llama is not None:
        try:
            with LlamaServer(llama, OCR_VLM, logs) as server:
                results["paddleocr-vl"] = _score_ocr(
                    items,
                    lambda it: server.chat(_image_content(pack_zip.read(it["image"]), "OCR:"), 256, temperature=0)[0],
                )
        except Exception as exc:
            results["paddleocr-vl"] = {"error": str(exc)}
    return results


def stage_hand(pack_zip: zipfile.ZipFile, manifest: dict, llama: Path | None, logs: Path) -> dict:
    from kutoon_engine.ocr.handwriting import MAX_TOKENS, PROMPT, clean_reading

    if llama is None:
        return {"error": "没有 llama-server"}
    rows = []
    with LlamaServer(llama, HAND_VLM, logs) as server:
        started = time.perf_counter()
        for item in manifest["sfx"]:
            raw, _ = server.chat(_image_content(pack_zip.read(item["image"]), PROMPT), MAX_TOKENS, temperature=0)
            read = clean_reading(raw) or ""
            rows.append(
                {
                    "id": item["id"],
                    "reference": item["reference"],
                    "read": read,
                    "exact": _norm(read) == _norm(item["reference"]),
                    "jamo": round(jamo_similarity(item["reference"], read), 3),
                }
            )
        seconds = time.perf_counter() - started
    n = max(1, len(rows))
    return {
        "model": HAND_VLM,
        "n": len(rows),
        "exact": sum(r["exact"] for r in rows),
        "jamo": round(sum(r["jamo"] for r in rows) / n, 3),
        "seconds": round(seconds, 1),
        "rows": rows,
    }


def stage_llm(manifest: dict, llama: Path | None, logs: Path, models: tuple[str, ...]) -> dict:
    from kutoon_engine.translate.draft import SAMPLING, clean_output

    if llama is None:
        return {"error": "没有 llama-server"}
    sampling = {k: v for k, v in SAMPLING.items() if k != "repetition_penalty"}
    sampling["repeat_penalty"] = SAMPLING.get("repetition_penalty", 1.0)  # llama.cpp's name
    results: dict = {}
    for model in models:
        idle = gpu_memory_used()
        try:
            with LlamaServer(llama, model, logs) as server:
                loaded = gpu_memory_used()
                rows, speeds, prompt_speeds = [], [], []
                started = time.perf_counter()
                for item in manifest["draft"]:
                    text, timings = server.chat(item["prompt"], min(1024, 96 * item["lines"] + 64), **sampling)
                    if timings.get("predicted_per_second"):
                        speeds.append(timings["predicted_per_second"])
                    if timings.get("prompt_per_second"):
                        prompt_speeds.append(timings["prompt_per_second"])
                    rows.append(
                        {
                            "id": item["id"],
                            "source": item["source"],
                            "draft": clean_output(text),
                            "mac_draft": item["mac_draft"],
                            "final": item["final"],
                        }
                    )
                seconds = time.perf_counter() - started
        except Exception as exc:
            results[model] = {"error": str(exc)}
            continue
        results[model] = {
            "n": len(rows),
            "seconds": round(seconds, 1),
            "tokens_per_second": round(sorted(speeds)[len(speeds) // 2], 1) if speeds else None,
            "prompt_tokens_per_second": round(sorted(prompt_speeds)[len(prompt_speeds) // 2], 1)
            if prompt_speeds
            else None,
            "vram_mib": None if idle is None or loaded is None else round(loaded - idle),
            "rows": rows,
        }
    return results


def stage_redraw(pack_zip: zipfile.ZipFile, manifest: dict, out: Path) -> dict:
    """FLUX.2 Klein 4B with diffusers on CUDA; outputs saved next to the Mac's for comparison."""
    try:
        import torch
        from diffusers import Flux2KleinPipeline
    except ImportError as exc:
        return {"error": f"没有 CUDA 环境（{exc}）：用 windows-bench.ps1 -Redraw 运行"}
    if not torch.cuda.is_available():
        return {"error": "torch 检测不到 CUDA 显卡"}
    from kutoon_engine.inpaint.generative import MAX_SIDE, PROMPT, SEED

    folder = out / "redraw"
    folder.mkdir(parents=True, exist_ok=True)
    results: dict = {"gpu": torch.cuda.get_device_name(0), "modes": {}}
    for mode in ("bf16-offload", "bf16"):
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
        try:
            pipe = Flux2KleinPipeline.from_pretrained("black-forest-labs/FLUX.2-klein-4B", torch_dtype=torch.bfloat16)
            if mode == "bf16-offload":
                pipe.enable_model_cpu_offload()
            else:
                pipe.to("cuda")
            rows = []
            for item in manifest["redraw"]:
                image = Image.open(io.BytesIO(pack_zip.read(item["image"]))).convert("RGB")
                scale = min(1.0, MAX_SIDE / max(image.size))
                size = (max(64, int(image.width * scale) // 16 * 16), max(64, int(image.height * scale) // 16 * 16))
                started = time.perf_counter()
                result = pipe(
                    image=image.resize(size),
                    prompt=PROMPT,
                    num_inference_steps=4,
                    generator=torch.Generator("cuda").manual_seed(SEED),
                    width=size[0],
                    height=size[1],
                ).images[0]
                torch.cuda.synchronize()
                seconds = time.perf_counter() - started
                result.resize(image.size).save(folder / f"{item['id']}.{mode}.png")
                rows.append({"id": item["id"], "size": list(size), "seconds": round(seconds, 2)})
            del pipe
            results["modes"][mode] = {
                "peak_vram_mib": round(torch.cuda.max_memory_allocated() / 2**20),
                "median_seconds": sorted(r["seconds"] for r in rows)[len(rows) // 2] if rows else None,
                "rows": rows,
            }
        except Exception as exc:
            results["modes"][mode] = {"error": f"{type(exc).__name__}: {exc}"}
    for item in manifest["redraw"]:  # inputs and the Mac's result, for side-by-side viewing
        (folder / f"{item['id']}.input.png").write_bytes(pack_zip.read(item["image"]))
        if "mac" in item:
            (folder / f"{item['id']}.mac.png").write_bytes(pack_zip.read(item["mac"]))
    return results


# ---------------------------------------------------------------------------- report


def summary(report: dict) -> str:
    lines = [f"# Windows 实测结果（{report.get('chapter', '')}）", ""]
    hw = report.get("hw", {})
    if "hardware" in hw:
        h, rec = hw["hardware"], hw["recommendation"]
        gpu = h.get("gpu") or {}
        lines += [
            f"- 电脑：{h['cpu']}，内存 {h['memory_gb']}GB，显卡 {gpu.get('name', '无')} {gpu.get('memory_gb', '')}GB",
            f"- 推荐档位：{rec['tier']}（{'；'.join(rec['reasons'])}）",
            "",
        ]
    if "ocr" in report:
        lines += [
            "## 韩文对白 OCR（与审核过的原文比，字符错误率越低越好）",
            "",
            "| 方案 | 完全一致 | 平均错误率 | 总耗时 |",
            "|---|---|---|---|",
        ]
        for name, r in report["ocr"].items():
            if "error" in r:
                lines.append(f"| {name} | 失败：{r['error'][:80]} | | |")
            else:
                lines.append(f"| {name} | {r['exact']}/{r['n']} | {r['mean_cer']:.1%} | {r['seconds']}s |")
        lines.append("")
    hand = report.get("hand")
    if hand:
        lines += ["## 手写拟声词（ko-hand-ocr-vl GGUF）", ""]
        lines.append(
            f"- 失败：{hand['error']}"
            if "error" in hand
            else f"- 完全对 {hand['exact']}/{hand['n']}，字母相似度 {hand['jamo']:.0%}，耗时 {hand['seconds']}s"
        )
        lines.append("")
    if "error" in report.get("llm", {}):
        lines += ["## 本地初译", "", f"- 失败：{report['llm']['error']}", ""]
    elif "llm" in report:
        lines += [
            "## 本地初译",
            "",
            "| 模型 | 生成速度 | 读入速度 | 显存 | 40 句耗时 |",
            "|---|---|---|---|---|",
        ]
        for name, r in report["llm"].items():
            if "error" in r:
                lines.append(f"| {name} | 失败：{r['error'][:80]} | | | |")
            else:
                vram = f"{r['vram_mib']} MiB" if r["vram_mib"] is not None else "—"
                lines.append(
                    f"| {name} | {r['tokens_per_second']} tok/s | {r['prompt_tokens_per_second']} tok/s"
                    f" | {vram} | {r['seconds']}s |"
                )
        lines.append("")
    redraw = report.get("redraw")
    if redraw:
        lines += ["## 生成式重画（FLUX.2 Klein 4B，diffusers）", ""]
        if "error" in redraw:
            lines.append(f"- 未运行：{redraw['error']}")
        else:
            for mode, r in redraw["modes"].items():
                lines.append(
                    f"- {mode}："
                    + (
                        f"失败 {r['error'][:120]}"
                        if "error" in r
                        else f"每处中位 {r['median_seconds']}s，显存峰值 {r['peak_vram_mib']} MiB"
                    )
                )
        lines.append("")
    return "\n".join(lines)


def run(pack_path: Path, out: Path, stages: tuple[str, ...], llama: Path | None, models: tuple[str, ...]) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    logs = out / "logs"
    logs.mkdir(exist_ok=True)
    report_path = out / "report.json"
    report: dict = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    with zipfile.ZipFile(pack_path) as z:
        manifest = json.loads(z.read("manifest.json"))
        report["chapter"] = manifest["chapter"]
        if llama is not None:
            report["llama"] = {"build": LLAMA_BUILD, "path": str(llama), "devices": llama_devices(llama)}
            print("llama.cpp 可用设备：" + ("; ".join(report["llama"]["devices"]) or "只有 CPU"), flush=True)
        for stage in stages:
            print(f"== {stage}", flush=True)
            started = time.perf_counter()
            if stage == "hw":
                report["hw"] = stage_hw()
            elif stage == "ocr":
                report["ocr"] = stage_ocr(z, manifest, llama, logs)
            elif stage == "hand":
                report["hand"] = stage_hand(z, manifest, llama, logs)
            elif stage == "llm":
                report["llm"] = stage_llm(manifest, llama, logs, models)
            elif stage == "redraw":
                report["redraw"] = stage_redraw(z, manifest, out)
            print(f"   完成（{time.perf_counter() - started:.0f}s）", flush=True)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "report.md").write_text(summary(report), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kutoon_engine.eval.windows_bench")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pack", help="on the Mac: crops and references of a reviewed chapter")
    p.add_argument("raw", type=Path)
    p.add_argument("-o", "--out", type=Path, default=Path("bench.zip"))
    r = sub.add_parser("run", help="on Windows: run the stages and write report.json / report.md")
    r.add_argument("pack", type=Path)
    r.add_argument("-o", "--out", type=Path, default=Path("bench-results"))
    r.add_argument("--stages", default="hw,ocr,hand,llm", help=f"comma separated, from {','.join(STAGES)}")
    r.add_argument("--llama-server", type=Path, default=None, help="llama-server executable (default: download)")
    r.add_argument("--llama-backend", choices=sorted(LLAMA_ASSETS), default=None, help="default: by the GPU")
    r.add_argument("--no-llama", action="store_true", help="skip the stages that need llama-server")
    r.add_argument("--cache", type=Path, default=None, help="downloads (llama.cpp, models)")
    r.add_argument("--models", default=",".join(DRAFT_MODELS), help="draft models (llama-server -hf names)")
    args = parser.parse_args(argv)
    if args.command == "pack":
        counts = pack(args.raw, args.out)
        print(f"wrote {args.out}: {counts}")
        return 0
    stages = tuple(s.strip() for s in args.stages.split(",") if s.strip())
    unknown = set(stages) - set(STAGES)
    if unknown:
        parser.error(f"unknown stages: {', '.join(sorted(unknown))}")
    cache = args.cache or Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "Kutoon" / "bench"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("LLAMA_CACHE", str(cache / "models"))  # where llama-server -hf keeps the GGUFs
    llama = args.llama_server
    if llama is None and not args.no_llama and set(stages) & {"ocr", "hand", "llm"}:
        llama = fetch_llama(cache, args.llama_backend)
        print(f"llama-server：{llama}", flush=True)
    report = run(args.pack, args.out, stages, llama, tuple(m for m in args.models.split(",") if m))
    print(summary(report))
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.exit(main())
