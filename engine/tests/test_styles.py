"""A work's style sheet: which style a region letters with, what a style changes, and the
punctuation rules."""

from __future__ import annotations

import numpy as np

from kutoon_engine.schemas import (
    LetteringRules,
    LetterStyle,
    RegionKind,
    RegionOrigin,
    ReviewRegion,
    TypesetDefaults,
    TypesetStyle,
)
from kutoon_engine.typeset import lettering as lt
from kutoon_engine.typeset.styles import BUILTIN, punctuate, style_of

PAGE = np.full((600, 400, 3), 255, np.uint8)
SLICE = lt.SliceImages("1.png", PAGE, PAGE, 1.0, 0.0, 600.0)


def _caption(**update) -> ReviewRegion:
    base = ReviewRegion(
        id="a",
        kind=RegionKind.TEXT,
        origin=RegionOrigin.AUTO,
        bubble_box=None,
        text_box=[60, 100, 340, 300],
        score=0.9,
        translation="旁白文字，长一点的一句话",
    )
    return base.model_copy(update=update)


def test_a_region_uses_its_own_style_else_its_kinds_default() -> None:
    defaults = TypesetDefaults()
    assert style_of(defaults, _caption()).id == "caption"
    assert style_of(defaults, _caption(kind=RegionKind.BUBBLE, bubble_box=[0, 0, 9, 9])).id == "dialogue"
    assert style_of(defaults, _caption(kind=RegionKind.SFX)).id == "sfx"
    assert style_of(defaults, _caption(kind=RegionKind.SFX), soft=True).id == "sfx-soft"
    assert style_of(defaults, _caption(style="shout")).id == "shout"
    assert style_of(defaults, _caption(style="gone")).id == "caption"  # a deleted style: the default
    custom = TypesetDefaults(rules=LetteringRules(caption_style="small"))
    assert style_of(custom, _caption()).id == "small"


def test_a_fixed_size_style_letters_at_that_share_of_the_page() -> None:
    sheet = [*BUILTIN[:4], LetterStyle(id="caption", name="旁白", size_mode="fixed", size_fixed=0.05)]
    sheet = [s for s in sheet if s.id != "caption"] + [sheet[-1]]
    drawn = lt.letter(_caption(), SLICE, 400, TypesetDefaults(styles=sheet))
    assert drawn.font_size == 20  # 5% of 400


def test_a_style_caps_the_automatic_size_and_sets_the_look() -> None:
    auto = lt.letter(_caption(), SLICE, 400)
    capped = TypesetDefaults(
        styles=[LetterStyle(id="caption", name="旁白", size_max=0.03, color="#FF0000", align="left")]
    )
    drawn = lt.letter(_caption(), SLICE, 400, capped)
    assert drawn.font_size <= 12 < auto.font_size
    assert drawn.style.fill[:3] == (1.0, 0.0, 0.0) and drawn.align == "left"
    # The region's own adjustment wins over its style.
    own = lt.letter(_caption(typeset=TypesetStyle(color="#00FF00")), SLICE, 400, capped)
    assert own.style.fill[:3] == (0.0, 1.0, 0.0)


def test_punctuation_rules() -> None:
    rules = LetteringRules(ellipsis="……", marks="full", quotes="corner", tilde="full", period="drop")
    assert punctuate("真的吗?! 等等...“好”~。", rules) == "真的吗？！ 等等……「好」～"
    assert punctuate("嗯…。", LetteringRules(ellipsis="…", period="drop")) == "嗯…"
    assert punctuate("什么？！", LetteringRules()) == "什么?!"  # the default: compact ?! as before
    assert punctuate("好啊。。。", LetteringRules()) == "好啊。。。"  # auto ellipsis leaves it to the typesetter


def test_rules_reach_the_lettering() -> None:
    defaults = TypesetDefaults(rules=LetteringRules(ellipsis="···", period="drop"))
    drawn = lt.letter(_caption(translation="就这样……。"), SLICE, 400, defaults)
    assert "".join(drawn.lines) == "就这样···"


def test_a_region_style_is_set_and_cleared_by_an_edit() -> None:
    from kutoon_engine.review.edits import apply_ops
    from kutoon_engine.schemas import ChapterRegions, RegionUpdate

    doc = ChapterRegions(revision=0, layout_hash="x", detection=None, regions=[_caption()], suppressed=[])
    styled = apply_ops(doc, [RegionUpdate(id="a", style="thought")], 400, 600)
    assert styled.regions[0].style == "thought"
    cleared = apply_ops(styled, [RegionUpdate(id="a", clear_style=True)], 400, 600)
    assert cleared.regions[0].style is None
