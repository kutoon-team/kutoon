"""The system OCR of each platform, on a rendered line of text (runs on CI's macOS and Windows)."""

from __future__ import annotations

import sys

import pytest
from PIL import Image, ImageDraw, ImageFont

from kutoon_engine.ocr import system_recognizer


def _line(text: str) -> Image.Image:
    image = Image.new("RGB", (900, 160), "white")
    font = ImageFont.load_default(size=72)
    ImageDraw.Draw(image).text((30, 40), text, fill="black", font=font)
    return image


@pytest.mark.skipif(sys.platform not in ("darwin", "win32"), reason="system OCR: macOS or Windows")
def test_system_ocr_reads_a_rendered_line() -> None:
    recognizer = system_recognizer(("en-US",))
    lines = recognizer.recognize(_line("HELLO WORLD"))
    text = " ".join(line.text for line in lines).upper()
    assert "HELLO" in text and "WORLD" in text
    assert all(0 <= line.top <= 1 and 0 <= line.left <= 1 for line in lines)
