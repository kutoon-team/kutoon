"""PaddleOCR-VL-1.6 (GGUF on llama.cpp): the accurate OCR on Windows (M5 P1).

Windows benchmark, 第01话, 75 reviewed dialogue lines (docs/windows-bench.md, 2026-12-18):
PaddleOCR-VL 62 exact / 7.3% CER, Windows.Media.Ocr 48 / 15.8%, RapidOCR PP-OCRv5 47 / 19.0%.
Its failure mode is a short, stylised bubble read as Japanese or noise ("하…" → "\\(5k\\)",
"아후." → "ひなえ…"): such answers are not Korean text, so the system OCR reads that crop instead.
It reads the plain crop (the enhanced one is tuned for Apple Vision).
"""

from __future__ import annotations

import base64
import io
import logging
import re

from PIL import Image

from kutoon_engine.ocr.prep import enhance
from kutoon_engine.ocr.text import OcrLine

log = logging.getLogger(__name__)

MODEL = "paddleocr-vl-1.6"
MODEL_FILE = "PaddleOCR-VL-1.6-GGUF.gguf"
MMPROJ_FILE = "PaddleOCR-VL-1.6-GGUF-mmproj.gguf"
PROMPT = "OCR:"  # the model card's instruction for plain text recognition
MAX_TOKENS = 256
#: The model gives no confidence; a line it read is about as reliable as Vision's 0.9.
CONFIDENCE = 0.9

_HANGUL = re.compile(r"[가-힣]")
_KANA = re.compile(r"[぀-ヿ]")
_LETTERS = re.compile(r"[가-힣ㄱ-ㆎA-Za-z0-9぀-ヿ一-鿿]")


def is_korean_text(text: str) -> bool:
    """Hangul that dominates the letters, and no kana: what a Korean bubble reads as."""
    letters = _LETTERS.findall(text)
    hangul = len(_HANGUL.findall(text))
    return hangul > 0 and not _KANA.search(text) and hangul >= 0.6 * len(letters)


class VlmRecognizer:
    """Reads a crop with the VLM, or with `fallback` (the system OCR) when its answer is not Korean.

    `chat(content, max_tokens)` sends one OpenAI-style user message (a running LlamaServer).
    """

    name = "paddleocr-vl"
    reads_plain = True  # `recognize_region` passes the plain crop

    def __init__(self, chat, fallback) -> None:
        self._chat = chat
        self.fallback = fallback
        self.fallbacks = 0

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        out = io.BytesIO()
        image.convert("RGB").save(out, "PNG")
        url = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
        content = [{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": PROMPT}]
        try:
            text, _ = self._chat(content, MAX_TOKENS, temperature=0)
        except Exception as exc:  # a crashed or busy server must not lose the crop
            log.warning("paddleocr-vl failed on a crop (%s): system OCR reads it", exc)
            text = ""
        lines = [line.strip() for line in text.replace("\r", "").split("\n") if line.strip()]
        if lines and is_korean_text("\n".join(lines)):
            n = len(lines)
            return [OcrLine(text=line, confidence=CONFIDENCE, top=i / n, left=0.0) for i, line in enumerate(lines)]
        self.fallbacks += 1
        if self.fallback is None:
            return []
        return self.fallback.recognize(enhance(image)) or self.fallback.recognize(image)
