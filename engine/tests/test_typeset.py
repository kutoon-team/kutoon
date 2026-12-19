"""The engine's lettering rules (M5 P2): platform-independent properties, not pixel sizes
(the Windows runner letters with Microsoft YaHei where the Mac has PingFang)."""

from __future__ import annotations

from kutoon_engine.typeset import text as tx
from kutoon_engine.typeset.fonts import FONTS
from kutoon_engine.typeset.layout import ELLIPSE, Rect, Style, Typesetter

STYLE = Style("PingFangSC-Regular", (0, 0, 0, 1))


def width_at(size: float):
    return lambda s: FONTS.measure(STYLE.font_name, size, s)


def test_comic_punctuation() -> None:
    assert tx.normalize("真的吗？！") == "真的吗?!"
    assert tx.normalize("好吧。") == "好吧。"
    assert tx.normalize("等等...") == "等等……"


def test_stub_lines() -> None:
    assert tx.is_stub("我")
    assert tx.is_stub("对！")
    assert not tx.is_stub("我们")
    assert not tx.is_stub("啊…", leading=True)  # a hesitation on the first line is lettering
    assert tx.paragraphs("我\n吃点东西…", verbatim=False) == ["我吃点东西…"]
    assert tx.paragraphs("我\n吃点东西…", verbatim=True) == ["我", "吃点东西…"]


def test_words_and_names_stay_whole() -> None:
    assert "美度" in tx.segments("美度小姐……")
    assert tx.segments("现在够了吧…!!")[-1].endswith("…!!")  # punctuation sticks to its word
    lines = tx.wrap("越舒服的话，水也喷得越多嘛。", width_at(40), lambda _i: 200)
    assert all(line[0] not in tx.NO_LINE_START for line in lines)
    assert "".join(lines) == "越舒服的话，水也喷得越多嘛。"


def test_wrap_mends_a_lone_character() -> None:
    w = width_at(40)
    mended = tx.destub(["全都是因为", "我…"], w, lambda _i: 400)
    assert not any(tx.is_stub(line, leading=i == 0) for i, line in enumerate(mended))
    assert "".join(mended) == "全都是因为我…"


def test_phrases_and_splits() -> None:
    assert tx.phrases("啊…美度小姐…") == ["啊…", "美度小姐…"]
    assert tx.splits(3, 2) == [[(0, 0), (1, 2)], [(0, 1), (2, 2)]]


def test_fit_in_an_ellipse_keeps_inside_and_reads_well() -> None:
    setter = Typesetter()
    area = Rect(0, 0, 360, 240)
    layout = setter.layout("就这样，就算死掉也……", area, STYLE, shape=ELLIPSE, ceiling=60)
    assert "".join(layout.lines) == "就这样，就算死掉也……"
    assert len(layout.lines) * layout.line_height <= area.h + 1e-6
    for i, line in enumerate(layout.lines):
        assert setter.width(line, layout.font_size, STYLE) <= setter.line_limit(
            i, len(layout.lines), layout.font_size, area, ELLIPSE
        )
    assert not any(tx.is_stub(line, leading=i == 0) for i, line in enumerate(layout.lines))


def test_fixed_size_overflows_rather_than_shrinking() -> None:
    layout = Typesetter().layout_fixed("一二三四五六七八九十", Rect(0, 0, 100, 20), STYLE, 40)
    assert layout.font_size == 40 and len(layout.lines) > 1


def test_missing_glyphs_are_measured_in_a_fallback_font() -> None:
    runs = FONTS.runs("PingFangSC-Regular", 40, "好♡")
    assert "".join(r for _f, r in runs) == "好♡"
    assert FONTS.measure("PingFangSC-Regular", 40, "好♡") > FONTS.measure("PingFangSC-Regular", 40, "好")
