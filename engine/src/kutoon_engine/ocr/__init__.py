"""Source-text recognition for reviewed regions.

Engine choice (evaluated 2026-11-05 on samples/作品W1/第01话, 153 regions):
Apple Vision `VNRecognizeTextRequest` (ko-KR, accurate, *no* language correction) read
dialogue almost perfectly in ~8 s per chapter. PP-OCRv5 Korean mobile (RapidOCR) dropped
words and punctuation and took 16 s. Language correction was turned off because it
deleted profanity, "fixed" moans (읏 -> 웃) and broke ellipses. Stylized SFX are not
readable by either engine; the empty / tiny results are used as the SFX hint instead.
"""

from kutoon_engine.ocr.prep import crop_for_ocr, enhance, raw_crop
from kutoon_engine.ocr.sfx import looks_like_sfx
from kutoon_engine.ocr.text import OcrLine, clean_lines

__all__ = [
    "OcrLine",
    "clean_lines",
    "crop_for_ocr",
    "enhance",
    "looks_like_sfx",
    "raw_crop",
    "recognize_region",
    "system_recognizer",
]


def system_recognizer(languages: tuple[str, ...]):
    """The operating system's own OCR: Apple Vision on macOS, Windows.Media.Ocr on Windows."""
    import sys

    if sys.platform == "win32":
        from kutoon_engine.ocr.windows import WindowsOcrRecognizer

        return WindowsOcrRecognizer(languages)
    from kutoon_engine.ocr.vision import VisionRecognizer

    return VisionRecognizer(languages)


def recognize_region(recognizer, reader, region) -> tuple[str | None, float | None]:
    """Enhanced crop first; if that reads nothing, the plain crop (each wins on different regions)."""
    plain = raw_crop(reader, region)
    if plain is None:
        return None, None
    if getattr(recognizer, "reads_plain", False):  # a VLM: reads the crop as is, falls back itself
        return clean_lines(recognizer.recognize(plain))
    text, confidence = clean_lines(recognizer.recognize(enhance(plain)))
    if text is None:
        text, confidence = clean_lines(recognizer.recognize(plain))
    return text, confidence
