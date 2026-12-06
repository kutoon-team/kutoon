"""Hand-drawn SFX reader: the `ko-hand-ocr-vl` VLM (Qwen3.5-0.8B fine-tuned on Hangul handwriting).

Apple Vision returns nothing or noise for stylised webtoon onomatopoeia. Evaluated 2026-11-04 on
the 31 unreadable SFX of 第01话 (exact / jamo similarity): ko-hand-ocr-vl 17 / 82%, Qwen3.5-4B
9 / 58%, PaddleOCR-VL-1.6 5, Qwen3-VL-4B 5, Qwen2.5-VL-7B 4, GOT-OCR2 and Donut 0 (Claude Opus,
cloud: 24 / 91%). Its misses are mostly one letter off (꾸욱 for 쭈욱), which the polish step
resolves from context, so the reading goes to DeepSeek as a hint, never straight into the page.

On a crop without text it invents something ("2021.01.17"): only Hangul answers are kept.
"""

from __future__ import annotations

import re
import tempfile
import threading
from pathlib import Path

from PIL import Image

MODEL_NAME = "ko-hand-ocr-vl"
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
    """Loads lazily; one generation at a time (MLX models are not re-entrant)."""

    name = MODEL_NAME

    def __init__(self, model_dir: Path) -> None:
        self.model_dir = model_dir
        self._lock = threading.Lock()
        self._model = None
        self._processor = None
        self._config = None

    def _load(self) -> None:
        from mlx_vlm import load
        from mlx_vlm.utils import load_config

        self._model, self._processor = load(str(self.model_dir))
        self._config = load_config(str(self.model_dir))

    def read(self, image: Image.Image) -> str | None:
        from mlx_vlm import generate
        from mlx_vlm.prompt_utils import apply_chat_template

        with self._lock:
            if self._model is None:
                self._load()
            prompt = apply_chat_template(self._processor, self._config, PROMPT, num_images=1, enable_thinking=False)
            # mlx-vlm takes image paths; a temp PNG keeps its own preprocessing (as evaluated).
            with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
                image.convert("RGB").save(tmp.name)
                result = generate(
                    self._model,
                    self._processor,
                    prompt,
                    [tmp.name],
                    max_tokens=MAX_TOKENS,
                    temperature=0.0,
                    verbose=False,
                )
        text = result.text if hasattr(result, "text") else str(result)
        return clean_reading(re.sub(r"<think>.*?</think>", "", text, flags=re.S))

    def close(self) -> None:
        """Frees the ~1.4 GB of weights between jobs."""
        with self._lock:
            self._model = self._processor = self._config = None
            try:
                import mlx.core as mx

                mx.clear_cache()
            except Exception:
                pass
