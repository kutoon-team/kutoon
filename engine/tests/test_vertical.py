"""竖排 (vertical Chinese lettering for manga): when it is chosen, how columns are fitted and drawn."""

from __future__ import annotations

import numpy as np
from PIL import Image

from kutoon_engine.review.service import lettering_defaults
from kutoon_engine.schemas import (
    RegionKind,
    RegionOrigin,
    ReviewRegion,
    TypesetDefaults,
    TypesetStyle,
    WorkSettings,
)
from kutoon_engine.strip import build_layout
from kutoon_engine.typeset import lettering as lt
from kutoon_engine.typeset import vertical as vt
from kutoon_engine.typeset.layout import Rect
from kutoon_engine.typeset.preview import ChapterPreview
from kutoon_engine.typeset.render import render_slice

PAGE = np.full((600, 600, 3), 255, np.uint8)
SLICE = lt.SliceImages("1.png", PAGE, PAGE, 1.0, 0.0, 600.0)
AUTO = TypesetDefaults(writing="auto")


def caption(box: list[float], text: str = "你这家伙插什么嘴啊混蛋", **kw) -> ReviewRegion:
    return ReviewRegion(
        id="c", kind=RegionKind.TEXT, origin=RegionOrigin.AUTO, bubble_box=None, text_box=box, score=0.9,
        translation=text, **kw,
    )  # fmt: skip


def test_when_text_is_set_vertically() -> None:
    tall, wide = caption([100, 50, 200, 500]), caption([50, 100, 550, 200])
    assert lt.wants_vertical(tall, AUTO, TypesetStyle()) and not lt.wants_vertical(wide, AUTO, TypesetStyle())
    assert not lt.wants_vertical(tall, TypesetDefaults(writing="horizontal"), TypesetStyle())
    assert lt.wants_vertical(wide, TypesetDefaults(writing="vertical"), TypesetStyle())
    assert not lt.wants_vertical(tall, AUTO, TypesetStyle(direction="horizontal")), "a box set by hand wins"
    assert lt.wants_vertical(wide, AUTO, TypesetStyle(direction="vertical"))
    sfx = tall.model_copy(update={"kind": RegionKind.SFX})
    assert not lt.wants_vertical(sfx, AUTO, TypesetStyle()), "SFX keep their own arrangement"
    # Unset, the comic's language decides: manga by itself, webtoons horizontal.
    assert lettering_defaults(WorkSettings(source_language="ja")).writing == "auto"
    assert lettering_defaults(WorkSettings(source_language="ko")).writing == "horizontal"
    chosen = WorkSettings(source_language="ja", typeset_defaults=TypesetDefaults(writing="horizontal"))
    assert lettering_defaults(chosen).writing == "horizontal"


def test_turning_a_frame_and_back() -> None:
    r = Rect(10, 20, 30, 70)
    assert vt.unturned(vt.turned(r)) == r
    assert vt.column_length("你好!?", 40) == 120  # two marks share one cell
    assert vt.column_length("ab", 40) == 2 * 40 * vt.NARROW_ADVANCE


def test_columns_fill_a_tall_box_right_to_left() -> None:
    region = caption([200, 40, 320, 560])
    drawn = lt.letter(region, SLICE, 600, AUTO)
    assert drawn is not None and drawn.vertical and len(drawn.lines) >= 1
    assert "".join(drawn.lines) == "你这家伙插什么嘴啊混蛋"
    size = drawn.font_size
    assert all(vt.column_length(c, size) <= 520 + 1 for c in drawn.lines), "each column fits the box's height"
    if len(drawn.lines) > 1:
        assert vt.column_x(drawn, 0) > vt.column_x(drawn, 1), "the first column is the rightmost"

    ink = render_slice(SLICE, [region], 600, defaults=AUTO).min(axis=2) < 128
    ys, xs = np.nonzero(ink)
    assert np.ptp(ys) > 3 * np.ptp(xs), "set as a column, not as lines"
    assert xs.min() >= 195 and xs.max() <= 325, "inside the box"
    horizontal = render_slice(SLICE, [region], 600, defaults=TypesetDefaults(writing="horizontal")).min(axis=2) < 128
    _hy, hx = np.nonzero(horizontal)
    assert np.ptp(hx) > np.ptp(xs), "the same box lettered horizontally runs wider"


def test_editor_sees_the_columns_block(tmp_path) -> None:
    Image.fromarray(PAGE).save(tmp_path / "1.png")
    preview = ChapterPreview(build_layout(tmp_path), "clean")
    (box,) = preview.lettering(0, [caption([200, 40, 320, 560])], AUTO, lt.Fonts())
    assert box.vertical and box.height > box.width
    assert abs(box.center_x - 260) < 30
    assert box.center_y - box.height / 2 >= 40 and box.center_y + box.height / 2 <= 560
