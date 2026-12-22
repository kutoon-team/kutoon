"""Suggest which free-text regions are sound effects.

Measured on the sample chapter: every free-text ("text" kind) region except the title art
and the credits line was a stylized SFX, and OCR returned nothing, garbage or at most four
syllables for them. Glyph colour did not separate them (many SFX are black/white).
Narration in webtoons sits in boxes/bubbles, so it is rarely in the free-text class.

The result is only a suggestion; the reviewer accepts or dismisses it in the app.
"""

from __future__ import annotations

from kutoon_engine.schemas import RegionKind
from kutoon_engine.script import letter_count

MAX_SFX_SYLLABLES = 4


def sfx_hint_reason(kind: RegionKind, text: str | None, language: str = "ko") -> str | None:
    """Why a region may be a sound effect ("short" / "unread"), or None."""
    if kind is RegionKind.TEXT:
        return "short" if letter_count(language, text) <= MAX_SFX_SYLLABLES else None
    if kind is RegionKind.BUBBLE:
        # Short dialogue ("하아…") stays dialogue; only a bubble with nothing readable is suspect
        # (on the sample: stylized "항", "아야—!" detected as bubbles).
        return "unread" if text is None else None
    return None  # SFX: already decided


def looks_like_sfx(kind: RegionKind, text: str | None) -> bool:
    return sfx_hint_reason(kind, text) is not None


def settle_hints(regions: list, names: set[str], in_dictionary) -> list:
    """Suggestions checked against what is known: a character's name or a term is not a sound
    effect (a caller's name on a phone screen, 이건율); a word of the SFX dictionary is one."""
    out = []
    for r in regions:
        if r.sfx_hint and r.kind is not RegionKind.SFX:
            word = letters(r.source_text)
            if word and word in names:
                r = r.model_copy(update={"sfx_hint": False, "sfx_hint_reason": None})
            elif word and in_dictionary(r.source_text or ""):
                r = r.model_copy(update={"kind": RegionKind.SFX, "sfx_hint": False, "sfx_hint_reason": None})
        out.append(r)
    return out


def letters(text: str | None) -> str:
    """Only the Hangul, kana and CJK letters of a text (spaces, dots and marks dropped)."""
    return "".join(
        c for c in (text or "") if "\uac00" <= c <= "\ud7a3" or "\u4e00" <= c <= "\u9fff" or "\u3041" <= c <= "\u30fa"
    )


def glossary_names(glossary) -> set[str]:
    """The source spellings of a work's characters (and their aliases) and terms."""
    names = set()
    for c in glossary.characters:
        names.add(letters(c.ko))
        names.update(letters(a.ko) for a in c.aliases)
    names.update(letters(t.ko) for t in glossary.terms)
    return {n for n in names if n}
