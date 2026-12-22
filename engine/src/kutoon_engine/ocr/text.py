"""Clean raw OCR lines into source text."""

from __future__ import annotations

import re
from dataclasses import dataclass

HANGUL = re.compile(r"[가-힣]")
_MEANINGFUL = re.compile(r"[가-힣ㄱ-ㆎA-Za-z0-9ぁ-ゖァ-ヺ一-鿿々]")
# Runs of dots / bullets / middle dots (Vision reads webtoon ellipses as "• • •", "..", "…..").
_DOTS = re.compile(r"(?:\s*[.•·∙‥…]){2,}")
# Windows OCR reads a webtoon ellipsis as one bullet ("후으•"); a bullet is never dialogue.
_BULLET = re.compile(r"\s*[•∙]")
_SPACES = re.compile(r"[ \t　]+")


@dataclass(frozen=True)
class OcrLine:
    text: str
    confidence: float
    top: float  # 0 = top of the crop, 1 = bottom
    left: float


def normalize_line(text: str) -> str:
    text = _DOTS.sub("…", text)
    text = _BULLET.sub("…", text)
    return _SPACES.sub(" ", text).strip()


def clean_lines(lines: list[OcrLine]) -> tuple[str | None, float | None]:
    """(text, lowest confidence) from OCR lines in reading order; (None, None) if nothing usable.

    Lines without any letter or digit ("/", ".", stray bullets) are dropped, except that a
    crop containing nothing but an ellipsis yields "…". Lines are
    ordered top to bottom (row tolerance 2% of the crop), then left to right.
    """
    kept = [ln for ln in lines if _MEANINGFUL.search(ln.text)]
    if not kept:
        # A bubble holding only dots ("……") is real content: silence / hesitation.
        dots = [ln for ln in lines if _DOTS.fullmatch(ln.text.strip())]
        return ("…", min(ln.confidence for ln in dots)) if dots else (None, None)
    kept.sort(key=lambda ln: (round(ln.top / 0.02), ln.left))
    text = "\n".join(t for t in (normalize_line(ln.text) for ln in kept) if t)
    return (text or None), min(ln.confidence for ln in kept)


def hangul_count(text: str | None) -> int:
    return len(HANGUL.findall(text or ""))
