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


def _canvas(w: int = 400, h: int = 200):
    import numpy as np
    import skia

    pixels = np.full((h, w, 4), 255, np.uint8)
    return pixels, skia.Surface(pixels, colorType=skia.kRGBA_8888_ColorType)


def _render(layout):
    import numpy as np

    from kutoon_engine.typeset.render import draw

    _pixels, surface = _canvas()  # the surface draws into these pixels: keep them alive
    with surface as canvas:
        draw(canvas, layout)
    return np.asarray(surface.makeImageSnapshot().toarray())[..., :3].copy()


def test_drawing_is_deterministic_and_inside_its_area() -> None:
    import numpy as np

    from kutoon_engine.typeset.layout import Layout

    jittered = Style("PingFangSC-Regular", (0.1, 0.1, 0.1, 1), (1, 1, 1, 1), 0.1, jitter=0.6)
    layout = Layout(Rect(50, 50, 300, 100), 60, ["呜呜呜"], jittered, 73.2)
    a, b = _render(layout), _render(layout)
    assert (a == b).all()  # the same hand-drawn wobble on every render and in the export
    ink = np.argwhere(a.min(axis=2) < 128)
    assert ink.size and ink[:, 0].min() >= 30 and ink[:, 0].max() <= 170


def test_rotation_turns_the_line() -> None:
    import numpy as np

    from kutoon_engine.typeset.layout import Layout

    plain = Layout(Rect(50, 50, 300, 100), 50, ["一一一一一"], STYLE, 61)
    turned = Layout(Rect(50, 50, 300, 100), 50, ["一一一一一"], STYLE, 61, rotation=0.5)

    def spread(img):
        ys = np.argwhere(img.min(axis=2) < 128)[:, 0]
        return ys.max() - ys.min()

    assert spread(_render(turned)) > spread(_render(plain)) * 3


def test_a_see_through_face_does_not_show_its_outline_inside() -> None:
    from kutoon_engine.typeset.layout import Layout

    def darkish(alpha: float) -> int:
        style = Style("PingFangSC-Regular", (1.0, 1.0, 1.0, alpha), (0.0, 0.0, 0.0, 1.0), 0.05)
        img = _render(Layout(Rect(0, 0, 400, 200), 120, ["国"], style, 146))
        return int((img.max(axis=2) < 200).sum())

    # White on white: only the outline's outer half shows. Had the face let the outline's inner
    # half through, the translucent version would add a grey ring inside every stroke.
    assert darkish(0.5) <= darkish(1.0) * 1.1 + 10


def test_a_sentence_final_particle_never_starts_a_line() -> None:
    assert tx.segments("还硬着呢……！")[-1] == "着呢……！"
    assert tx.segments("现在够了吧…!!")[-1] == "了吧…!!"
    assert tx.segments("啊，美度小姐…")[0] == "啊，"  # an interjection at the start stays where it is


def test_export_writes_every_page_with_the_mark_and_replaces_the_old_output(tmp_path) -> None:
    import numpy as np
    from PIL import Image

    from kutoon_engine.schemas import RegionKind, RegionOrigin, ReviewRegion
    from kutoon_engine.strip import build_layout
    from kutoon_engine.typeset.export import STANDARD_WATERMARK, export_chapter

    raw = tmp_path / "作品" / "1화" / "raw"
    (raw / ".comic_translate" / "clean").mkdir(parents=True)
    for name in ("1.png", "2.png"):
        page = Image.new("RGB", (400, 600), "white")
        page.save(raw / name)
        page.save(raw / ".comic_translate" / "clean" / name)
    layout = build_layout(raw)
    bubble = ReviewRegion(
        id="a",
        kind=RegionKind.BUBBLE,
        origin=RegionOrigin.AUTO,
        bubble_box=[60, 100, 340, 300],
        text_box=[100, 150, 300, 250],
        score=0.9,
        translation="你好，世界！",
    )
    stale = tmp_path / "作品" / "译图" / "第1话" / "old.jpg"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"x")
    out, files = export_chapter(layout, [bubble], ".comic_translate/clean", "zh-Hans")
    assert out == tmp_path / "作品" / "译图" / "第1话"
    assert [f.name for f in files] == ["1.jpg", "2.jpg"] and not stale.exists()
    first = np.asarray(Image.open(files[0]).convert("L"))
    assert first.shape == (600, 400), "the page keeps its size: the mark is over the picture"
    assert (first[:500] < 100).sum() > 200  # the translation is drawn on the first page
    # The mark, translucent, at the bottom centre: the white page there is a little darker, not black.
    mark = first[560:600, 150:250]
    assert (mark < 250).sum() > 30 and mark.min() > 60
    assert STANDARD_WATERMARK.opacity < 1


def test_moving_a_text_reuses_its_automatic_layout(monkeypatch) -> None:
    import numpy as np

    from kutoon_engine.schemas import RegionKind, RegionOrigin, ReviewRegion, TypesetStyle
    from kutoon_engine.typeset import lettering as lt

    calls = []
    real = lt.automatic
    monkeypatch.setattr(lt, "automatic", lambda *a, **k: calls.append(1) or real(*a, **k))
    page = np.full((600, 400, 3), 255, np.uint8)
    s = lt.SliceImages("1.png", page, page, 1.0, 0.0, 600.0)
    region = ReviewRegion(
        id="a",
        kind=RegionKind.TEXT,
        origin=RegionOrigin.AUTO,
        bubble_box=None,
        text_box=[100, 100, 300, 200],
        score=0.9,
        translation="旁白文字",
    )
    cache = lt.LetteringCache()
    first = lt.letter(region, s, 400, cache=cache)
    for dx in (5.0, 10.0, 15.0):  # a drag, a turn, a new colour
        moved = region.model_copy(update={"typeset": TypesetStyle(offset_x=dx, rotation=dx, color="#FF0000")})
        drawn = lt.letter(moved, s, 400, cache=cache)
        assert drawn.area.mid_x == first.area.mid_x + dx and drawn.lines == first.lines
    assert len(calls) == 1
    lt.letter(region.model_copy(update={"typeset": TypesetStyle(size=30)}), s, 400, cache=cache)
    assert len(calls) == 2  # a new size is a new automatic layout


def test_moving_a_text_moves_its_per_line_centres_too() -> None:
    from kutoon_engine.schemas import RegionKind, RegionOrigin, ReviewRegion, TypesetStyle
    from kutoon_engine.typeset import lettering as lt
    from kutoon_engine.typeset.layout import Layout, Rect

    region = ReviewRegion(
        id="a",
        kind=RegionKind.BUBBLE,
        origin=RegionOrigin.AUTO,
        bubble_box=[0, 0, 400, 300],
        text_box=None,
        score=0.9,
        translation="一行\n两行",
    )
    # An irregular bubble: each line has its own centre (strip x).
    auto = Layout(Rect(100, 100, 200, 100), 40, ["一行", "两行"], STYLE, 48, line_centers=[190.0, 210.0])
    manual = TypesetStyle(offset_x=50, offset_y=10)
    moved = lt.apply_manual(auto, region, "一行两行", manual, Typesetter())
    assert moved.line_centers == [240.0, 260.0] and moved.area.y == 110
    assert auto.line_centers == [190.0, 210.0]  # the cached automatic layout is left alone


def test_text_is_centred_in_a_box_filled_with_a_gradient() -> None:
    import numpy as np

    from kutoon_engine.typeset import bubble as bl
    from kutoon_engine.typeset.layout import Rect

    # A caption box: dark outline, inside fading from white (left) to grey (right), as 9화 #71.
    page = np.full((400, 600, 3), 40, np.uint8)
    page[100:300, 100:500] = 20  # the outline
    xs = np.linspace(255, 185, 380)
    page[110:290, 110:490] = np.repeat(xs[None, :, None], 180, axis=0).astype(np.uint8)
    mask = bl.detect_mask(page, 1.0, 0.0, Rect(100, 100, 400, 200), (250, 200))
    assert mask is not None
    left, right = mask.interval(180, 220, 250)
    assert left < 130 and right > 470, "the whole inside, grey end included"
    assert abs(mask.centroid_x - 300) < 15


def test_export_without_the_mark(tmp_path) -> None:
    import numpy as np
    from PIL import Image

    from kutoon_engine.strip import build_layout
    from kutoon_engine.typeset.export import export_chapter

    raw = tmp_path / "作品" / "1화"
    (raw / ".comic_translate" / "clean").mkdir(parents=True)
    Image.new("RGB", (400, 600), "white").save(raw / "1.png")
    Image.new("RGB", (400, 600), "white").save(raw / ".comic_translate" / "clean" / "1.png")
    _out, files = export_chapter(build_layout(raw), [], ".comic_translate/clean", "zh-Hans", watermark=None)
    assert (np.asarray(Image.open(files[0]).convert("L")) > 250).all()  # nothing drawn: no regions, no mark
