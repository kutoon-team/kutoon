"""Suggest which free-text regions are sound effects.

Measured on the sample chapter: every free-text ("text" kind) region except the title art
and the credits line was a stylized SFX, and OCR returned nothing, garbage or at most four
syllables for them. Glyph colour did not separate them (many SFX are black/white).
Narration in webtoons sits in boxes/bubbles, so it is rarely in the free-text class.

The result is only a suggestion; the reviewer accepts or dismisses it in the app.
"""

from __future__ import annotations

from kutoon_engine.ocr.text import hangul_count
from kutoon_engine.schemas import RegionKind

MAX_SFX_SYLLABLES = 4


def looks_like_sfx(kind: RegionKind, text: str | None) -> bool:
    if kind is RegionKind.TEXT:
        return hangul_count(text) <= MAX_SFX_SYLLABLES
    if kind is RegionKind.BUBBLE:
        # Short dialogue ("하아…") stays dialogue; only a bubble with nothing readable is suspect
        # (on the sample: stylized "항", "아야—!" detected as bubbles).
        return text is None
    return False  # SFX: already decided
