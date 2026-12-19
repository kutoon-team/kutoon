"""A work's style sheet (M5 P3): named lettering styles and the punctuation rules.

Every region letters with one style: the one set on it, else its kind's default from the rules
(对白 / 旁白 / 动作拟声词 / 轻声拟声词). A style's unset fields stay automatic; a region's own
adjustments (`typeset`) win over its style. The built-in sheet reproduces the automatic lettering
as it was before styles existed, so a work without a sheet letters exactly as before.
"""

from __future__ import annotations

import re

from kutoon_engine.schemas import LetteringRules, LetterStyle, ReviewRegion, TypesetDefaults
from kutoon_engine.typeset.layout import is_sfx

BUILTIN: tuple[LetterStyle, ...] = (
    LetterStyle(id="dialogue", name="对白"),
    LetterStyle(id="thought", name="心理", font="STYuanti-SC-Regular"),
    LetterStyle(id="shout", name="喊叫", font="PingFangSC-Semibold", size_max=0.08),
    LetterStyle(id="caption", name="旁白"),
    LetterStyle(id="small", name="框外小字", size_mode="fixed", size_fixed=0.034),
    LetterStyle(id="note", name="译注", size_mode="fixed", size_fixed=0.024),
    LetterStyle(id="sfx", name="动作拟声词"),
    LetterStyle(id="sfx-soft", name="轻声拟声词"),
)
BUILTIN_BY_ID = {s.id: s for s in BUILTIN}


def sheet(defaults: TypesetDefaults) -> dict[str, LetterStyle]:
    """The work's styles by id (the built-in ones when it has none of its own)."""
    return {s.id: s for s in (defaults.styles or BUILTIN)}


def style_of(defaults: TypesetDefaults, region: ReviewRegion, soft: bool = False) -> LetterStyle:
    """The style a region letters with: its own, else its kind's default (an SFX's soft default
    when its ink reads as a soft sound)."""
    styles = sheet(defaults)
    if region.style and region.style in styles:
        return styles[region.style]
    rules = defaults.rules
    if is_sfx(region):
        wanted = rules.sfx_soft_style if soft else rules.sfx_style
    elif region.kind.value == "bubble":
        wanted = rules.dialogue_style
    else:
        wanted = rules.caption_style
    return styles.get(wanted) or BUILTIN_BY_ID.get(wanted) or BUILTIN_BY_ID["dialogue"]


_ELLIPSIS = re.compile(r"(?:…+|\.{3,}|。{3,}|(?:···)+|(?:⋯)+)")
_MARKS = re.compile(r"[!?！？]{2,}")
_FINAL_PERIOD = re.compile(r"(?<![。.])。(?=\s*$)", re.MULTILINE)


def custom_punctuation(rules: LetteringRules) -> bool:
    """The work set its own ellipsis or ?! writing: the typesetter must not rewrite them again."""
    return rules.ellipsis != "auto" or rules.marks != "half"


def punctuate(text: str, rules: LetteringRules) -> str:
    """The text written as the work's rules say (ellipsis, ?!, quotes, tildes, final 。)."""
    if rules.ellipsis != "auto":
        text = _ELLIPSIS.sub(rules.ellipsis, text)
    if rules.marks == "full":
        text = text.replace("!", "！").replace("?", "？")
    elif rules.marks == "half":
        text = _MARKS.sub(lambda m: m.group(0).replace("！", "!").replace("？", "?"), text)
    if rules.quotes == "corner":
        text = text.translate(str.maketrans({"“": "「", "”": "」", "‘": "『", "’": "』"}))
    elif rules.quotes == "curly":
        text = text.translate(str.maketrans({"「": "“", "」": "”", "『": "‘", "』": "’"}))
    if rules.tilde == "full":
        text = text.replace("~", "～")
    elif rules.tilde == "half":
        text = text.replace("～", "~")
    if rules.period == "drop":
        text = _FINAL_PERIOD.sub("", text)
    return text
