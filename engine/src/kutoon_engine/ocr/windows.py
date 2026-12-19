"""The system OCR of Windows (Windows.Media.Ocr), the counterpart of Apple Vision on macOS.

Built in, no model to download; a language is available when its Windows language pack (with its
OCR feature) is installed: Settings → Time & language → Language & region → add 한국어 / 日本語.
It gives no confidence per line, so lines carry a neutral one (the review flags rely on it less).
"""

from __future__ import annotations

import sys
import threading

import numpy as np
from PIL import Image

from kutoon_engine.ocr.text import OcrLine

ENGINE_NAME = "windows-ocr"
NEUTRAL_CONFIDENCE = 0.9
#: BCP-47 tags of the Vision-style language codes the engine uses (ko-KR → ko).
_TAGS = {"ko-KR": "ko", "ja-JP": "ja", "zh-Hans": "zh-Hans", "en-US": "en-US"}


class WindowsOcrUnavailable(RuntimeError):
    pass


def _engine(language: str):
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    lang = Language(_TAGS.get(language, language))
    if not OcrEngine.is_language_supported(lang):
        raise WindowsOcrUnavailable(
            f"Windows 未安装「{lang.display_name}」的文字识别：在 设置 → 时间和语言 → 语言和区域 中添加该语言"
        )
    engine = OcrEngine.try_create_from_language(lang)
    if engine is None:
        raise WindowsOcrUnavailable(f"无法创建「{lang.display_name}」的文字识别")
    return engine


class WindowsOcrRecognizer:
    name = ENGINE_NAME

    def __init__(self, languages: tuple[str, ...] = ("ko-KR",)) -> None:
        if sys.platform != "win32":
            raise WindowsOcrUnavailable("Windows OCR requires Windows")
        try:
            self._engine = _engine(languages[0])
        except ImportError as exc:  # pragma: no cover - dependency missing
            raise WindowsOcrUnavailable(f"winrt OCR bindings missing: {exc}") from None
        self.languages = list(languages)
        self._lock = threading.Lock()

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine

        rgb = image.convert("RGB")
        limit = int(OcrEngine.max_image_dimension)
        if max(rgb.size) > limit:  # the engine refuses larger images
            scale = limit / max(rgb.size)
            rgb = rgb.resize((max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale))))
        w, h = rgb.size
        bgra = np.dstack([np.asarray(rgb)[..., ::-1], np.full((h, w), 255, np.uint8)])
        bitmap = SoftwareBitmap.create_copy_from_buffer(bgra.tobytes(), BitmapPixelFormat.BGRA8, w, h)
        with self._lock:
            result = self._engine.recognize_async(bitmap).get()
        lines = []
        for line in result.lines:
            rects = [word.bounding_rect for word in line.words]
            top = min((r.y for r in rects), default=0.0)
            left = min((r.x for r in rects), default=0.0)
            lines.append(OcrLine(text=line.text, confidence=NEUTRAL_CONFIDENCE, top=top / h, left=left / w))
        return lines
