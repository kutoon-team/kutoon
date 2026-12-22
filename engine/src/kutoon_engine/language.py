"""Source and target languages of a work.

The pipeline works in simplified Chinese internally (draft, polish, glossary, SFX dictionary);
traditional targets are converted with OpenCC at the end of polishing, so one glossary and one
SFX dictionary serve every Chinese variant (user decision 2026-11-05: skeleton + 繁体中文).
Korean has the whole pipeline; Japanese is translated by hand for now (detect, review, erase,
letter, export); the others are listed so the UI can show them as coming.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    supported: bool
    vision: tuple[str, ...] = ()  # Apple Vision recognition languages
    opencc: str | None = None  # simplified -> this variant
    ai: bool = True  # the AI steps (OCR, terms, drafts, polish) handle it; else translated by hand


SOURCES: dict[str, Language] = {
    "ko": Language("ko", "韩语", True, ("ko-KR",)),
    # Japanese manga: read right to left; translated by hand for now (the AI steps come with M7).
    "ja": Language("ja", "日语", True, ("ja-JP",), ai=False),
    "en": Language("en", "英语", False, ("en-US",)),
    "zh": Language("zh", "中文", False, ("zh-Hans", "zh-Hant")),
}

TARGETS: dict[str, Language] = {
    "zh-Hans": Language("zh-Hans", "简体中文", True),
    "zh-Hant": Language("zh-Hant", "繁體中文", True, opencc="s2t"),
    "zh-TW": Language("zh-TW", "繁體中文（台灣用語）", True, opencc="s2twp"),
    "zh-HK": Language("zh-HK", "繁體中文（香港）", True, opencc="s2hk"),
}

DEFAULT_SOURCE = "ko"
DEFAULT_TARGET = "zh-Hans"


def unsupported_reason(source: str, target: str) -> str | None:
    if source not in SOURCES:
        return f"未知的原文语言：{source}"
    if target not in TARGETS:
        return f"未知的译文语言：{target}"
    if not SOURCES[source].supported:
        return f"{SOURCES[source].name}漫画即将支持，目前只支持韩语"
    if not TARGETS[target].supported:
        return f"译成{TARGETS[target].name}即将支持"
    return None


@cache
def _converter(config: str):
    from opencc import OpenCC

    return OpenCC(config)


def convert_any(text: str | None, target: str) -> str | None:
    """Any Chinese (simplified or traditional) -> the target variant, via simplified."""
    if not text or target not in TARGETS:
        return text
    return convert(_converter("t2s").convert(text), target)


def convert(text: str | None, target: str) -> str | None:
    """Simplified Chinese -> the target variant (unchanged for zh-Hans)."""
    language = TARGETS.get(target)
    if not text or language is None or language.opencc is None:
        return text
    return _converter(language.opencc).convert(text)
