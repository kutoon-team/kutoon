"""What a comic's language is written in: which characters are its text, and what in a Chinese
translation shows a piece was left untranslated (Hangul; for Japanese, kana: its kanji are Chinese
characters a translation may well keep)."""

from __future__ import annotations

import re

HANGUL = re.compile(r"[가-힣]")
KANA = re.compile(r"[ぁ-ゖァ-ヺ]")
JAPANESE = re.compile(r"[ぁ-ゖァ-ヺー一-鿿々〆]")


def letters_of(language: str) -> re.Pattern[str]:
    """The characters a source text in `language` is made of."""
    return JAPANESE if language == "ja" else HANGUL


def letter_count(language: str, text: str | None) -> int:
    return len(letters_of(language).findall(text or ""))


def untranslated(language: str, text: str | None) -> bool:
    """A translation still holding the source language's own letters."""
    return bool((KANA if language == "ja" else HANGUL).search(text or ""))


def language_name(language: str) -> str:
    return {"ja": "日文", "en": "英文"}.get(language, "韩文")
