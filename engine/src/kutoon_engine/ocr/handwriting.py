"""Hand-drawn SFX reader: the `ko-hand-ocr-vl` VLM (Qwen3.5-0.8B fine-tuned on Hangul handwriting).

Apple Vision returns nothing or noise for stylised webtoon onomatopoeia. Evaluated 2026-11-04 on
the 31 unreadable SFX of 第01话 (exact / jamo similarity): ko-hand-ocr-vl 17 / 82%, Qwen3.5-4B
9 / 58%, PaddleOCR-VL-1.6 5, Qwen3-VL-4B 5, Qwen2.5-VL-7B 4, GOT-OCR2 and Donut 0 (Claude Opus,
cloud: 24 / 91%). Its misses are mostly one letter off (꾸욱 for 쭈욱), which the polish step
resolves from context, so the reading goes to DeepSeek as a hint, never straight into the page.

On a crop without text it invents something ("2021.01.17"): only Hangul answers are kept.
"""

from __future__ import annotations

import base64
import io
import re
import threading
from pathlib import Path

from PIL import Image

MODEL_NAME = "ko-hand-ocr-vl-gguf"  # the component (Settings → 可选组件)
MODEL_FILE = "ko-hand-ocr-vl-Q8_0.gguf"
MMPROJ_FILE = "mmproj-ko-hand-ocr-vl-F16.gguf"
#: The model card's own instruction ("read the characters written in this image as they are").
PROMPT = "이 이미지에 쓰인 글자를 그대로 읽어 적으세요. 글자만 출력하세요."
MAX_TOKENS = 24
CROP_MARGIN = 16  # px of context around the text box, as evaluated

_HANGUL = re.compile(r"[가-힣]")
_KEEP = re.compile(r"[^가-힣ㄱ-ㅎㅏ-ㅣ.!?~\-… ]")


def clean_reading(text: str) -> str | None:
    """Hangul (plus SFX punctuation) or None when the model produced no Korean."""
    text = _KEEP.sub("", text.replace("\\", "")).strip(" -")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(.)\1{5,}", r"\1\1\1", text)  # runaway repetition
    return text if _HANGUL.search(text) else None


class HandwritingReader:
    """The GGUF model on llama.cpp: started on the first crop, stopped by `close()` (end of a job).

    The MLX build (mlx-vlm) it replaced on 2026-12-18 read the same 21/28 SFX of 第01话 at half
    the speed; one runtime now serves the Mac and Windows alike.
    """

    name = "ko-hand-ocr-vl"

    def __init__(self, exe: Path, model: Path, mmproj: Path, log_file: Path | None = None) -> None:
        self._args = (exe, model, mmproj, log_file)
        self._lock = threading.Lock()
        self._server = None

    def read(self, image: Image.Image) -> str | None:
        from kutoon_engine.runtime.llama import LlamaServer

        out = io.BytesIO()
        image.convert("RGB").save(out, "PNG")
        url = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
        content = [{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": PROMPT}]
        with self._lock:
            if self._server is None:
                exe, model, mmproj, log_file = self._args
                server = LlamaServer(exe, model, mmproj=mmproj, log_file=log_file, context=2048)
                server.__enter__()
                self._server = server
            text, _ = self._server.chat(content, MAX_TOKENS, temperature=0)
        return clean_reading(re.sub(r"<think>.*?</think>", "", text, flags=re.S))

    def close(self) -> None:
        """Stops the server: its memory is returned between jobs."""
        with self._lock:
            if self._server is not None:
                self._server.__exit__(None, None, None)
                self._server = None
