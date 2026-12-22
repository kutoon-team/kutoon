"""manga-ocr (kha-white/manga-ocr-base): Japanese bubbles read locally.

A ViT encoder + Japanese BERT decoder trained on manga text: vertical columns, furigana left out,
one bubble at a time. Evaluated on 笑面夜叉 第4话 (2026-12-22), 16 bubbles read by hand: 13 exact
(the misses: a hand-drawn SFX, one kana, a quote style), 0.2 s each on the CPU; Apple Vision read
nothing from 11 of them (vertical Japanese). Hand-drawn SFX go to Gemini / Qwen instead.

Loaded with transformers directly; the decoder's vocabulary is one character per token, so the
ids are decoded from vocab.txt (its tokenizer would need MeCab, only to split words for training).
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from PIL import Image

from kutoon_engine.ocr.text import OcrLine

MODEL = "manga-ocr-base"
ENGINE_NAME = "manga-ocr"
MAX_LENGTH = 300
#: It gives no confidence; a bubble it read is about as reliable as Vision's 0.9.
CONFIDENCE = 0.9
_DOTS = re.compile(r"[・.]{2,}")


def _device() -> str:
    import torch

    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


class MangaOcrRecognizer:
    """Reads a whole bubble crop as is (`reads_plain`): one line of text, columns joined."""

    name = ENGINE_NAME
    reads_plain = True

    def __init__(self, folder: Path) -> None:
        from transformers import VisionEncoderDecoderModel, ViTImageProcessor

        self.device = _device()
        self.processor = ViTImageProcessor.from_pretrained(folder)
        self.model = VisionEncoderDecoderModel.from_pretrained(folder).to(self.device).eval()
        vocab = (folder / "vocab.txt").read_text(encoding="utf-8").splitlines()
        self.vocab = vocab
        self.special = {i for i, token in enumerate(vocab) if token.startswith("[") and token.endswith("]")}
        self._lock = threading.Lock()

    def read(self, image: Image.Image) -> str:
        import torch

        pixels = self.processor(image.convert("L").convert("RGB"), return_tensors="pt").pixel_values
        with self._lock, torch.inference_mode():
            ids = self.model.generate(pixels.to(self.device), max_length=MAX_LENGTH)[0].tolist()
        return clean(self.decode(ids))

    def decode(self, ids: list[int]) -> str:
        return "".join(
            self.vocab[i].removeprefix("##") for i in ids if i not in self.special and 0 <= i < len(self.vocab)
        )

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        text = self.read(image)
        return [OcrLine(text=text, confidence=CONFIDENCE, top=0.0, left=0.0)] if text else []


def clean(text: str) -> str:
    """Spaces dropped (Japanese has none), runs of dots written as an ellipsis (……: a bubble of
    dots alone is silence, kept as such by `clean_lines`)."""
    text = "".join(text.split()).replace("…", "...")
    return _DOTS.sub("……", text)
