"""Turned or distorted boxes (`ReviewRegion.quad`): kept with their box through edits, lettered
along them, erased only inside, read level by OCR."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from kutoon_engine.inpaint.clean import clean_chapter
from kutoon_engine.ocr.prep import raw_crop
from kutoon_engine.review import apply_ops
from kutoon_engine.review.geometry import apply_homography, homography, quad_frame, rect_corners
from kutoon_engine.schemas import (
    ChapterRegions,
    RegionKind,
    RegionOrigin,
    RegionUpdate,
    ReviewRegion,
    TypesetDefaults,
)
from kutoon_engine.strip import build_layout
from kutoon_engine.strip.reader import StripReader
from kutoon_engine.typeset import lettering as lt
from kutoon_engine.typeset.preview import ChapterPreview
from kutoon_engine.typeset.render import render_slice

W, H = 1000.0, 5000.0


def turned(cx: float, cy: float, w: float, h: float, deg: float) -> list[list[float]]:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return [
        [round(cx + x * c - y * s, 1), round(cy + x * s + y * c, 1)]
        for x, y in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))
    ]


def region(rid: str, box: list[float], kind=RegionKind.TEXT, **kw) -> ReviewRegion:
    return ReviewRegion(
        id=rid,
        kind=kind,
        origin=RegionOrigin.AUTO,
        bubble_box=box if kind is RegionKind.BUBBLE else None,
        text_box=None if kind is RegionKind.BUBBLE else box,
        score=0.9,
        **kw,
    )


def doc(*regions: ReviewRegion) -> ChapterRegions:
    return ChapterRegions(revision=1, layout_hash="x", detection=None, regions=list(regions), suppressed=[])


def test_geometry_straightens_a_turned_box() -> None:
    cx, cy, w, h, angle = quad_frame(turned(300, 400, 200, 80, 30))
    assert (round(cx), round(cy), round(w), round(h), round(math.degrees(angle))) == (300, 400, 200, 80, 30)
    m = homography(rect_corners(0, 0, 1, 1), [[10, 10], [30, 12], [28, 40], [8, 35]])
    assert np.allclose(apply_homography(m, rect_corners(0, 0, 1, 1)), [(10, 10), (30, 12), (28, 40), (8, 35)])


def test_the_box_is_the_quads_bounds_and_follows_it() -> None:
    quad = turned(300, 400, 200, 80, 30)
    out = apply_ops(doc(region("a", [200, 350, 400, 450])), [RegionUpdate(id="a", quad=quad)], W, H)
    a = out.regions[0]
    xs, ys = [p[0] for p in quad], [p[1] for p in quad]
    assert a.text_box == [min(xs), min(ys), max(xs), max(ys)] and a.quad == quad and a.edited

    # Moving the box (a plain box edit) carries the shape along.
    x0, y0, x1, y1 = a.text_box
    moved = apply_ops(out, [RegionUpdate(id="a", text_box=[x0 + 50, y0 + 100, x1 + 50, y1 + 100])], W, H).regions[0]
    assert moved.quad == [[x + 50, y + 100] for x, y in quad]

    # Back to an upright rectangle: the bounds stay.
    flat = apply_ops(out, [RegionUpdate(id="a", clear_quad=True)], W, H).regions[0]
    assert flat.quad is None and flat.text_box == a.text_box


def test_a_bubbles_shape_goes_when_it_becomes_text() -> None:
    bubble = region("b", [100, 100, 400, 300], RegionKind.BUBBLE)
    bubble = bubble.model_copy(update={"text_box": [150, 150, 350, 250]})
    shaped = apply_ops(doc(bubble), [RegionUpdate(id="b", quad=turned(250, 200, 260, 160, 10))], W, H)
    assert shaped.regions[0].quad is not None and shaped.regions[0].text_box == [150, 150, 350, 250]
    text = apply_ops(shaped, [RegionUpdate(id="b", kind=RegionKind.TEXT)], W, H).regions[0]
    assert text.quad is None and text.text_box == [150, 150, 350, 250]


PAGE = np.full((600, 600, 3), 255, np.uint8)
SLICE = lt.SliceImages("1.png", PAGE, PAGE, 1.0, 0.0, 600.0)


def _ink_angle(image: np.ndarray) -> float:
    ys, xs = np.nonzero(image.min(axis=2) < 128)
    cov = np.cov(np.vstack([xs, ys]))
    vals, vecs = np.linalg.eigh(cov)
    vx, vy = vecs[:, np.argmax(vals)]
    deg = math.degrees(math.atan2(vy, vx))
    return deg - 180 if deg > 90 else deg + 180 if deg < -90 else deg


def test_text_is_lettered_along_a_turned_box(tmp_path: Path) -> None:
    quad = turned(300, 300, 420, 70, 25)
    caption = region("c", [0, 0, 1, 1], translation="一二三四五六七八九十")
    caption = apply_ops(doc(caption), [RegionUpdate(id="c", quad=quad)], 600, 600).regions[0]
    drawn = lt.letter(caption, SLICE, 600)
    assert drawn is not None and drawn.warp is not None and len(drawn.lines) == 1
    image = render_slice(SLICE, [caption], 600)
    assert abs(_ink_angle(image) - 25) < 4, "the line runs along the box"

    Image.fromarray(PAGE).save(tmp_path / "1.png")
    preview = ChapterPreview(build_layout(tmp_path), "clean")
    (box,) = preview.lettering(0, [caption], TypesetDefaults(), lt.Fonts())
    assert round(box.frame_angle) == 25 and round(box.rotation) == 25
    assert abs(box.center_x - 300) < 3 and abs(box.center_y - 300) < 3


class FakeLama:
    def inpaint(self, image: np.ndarray, mask: np.ndarray) -> np.ndarray:
        out = image.copy()
        out[mask > 0] = (128, 128, 128)
        return out


def test_only_the_inside_of_a_turned_box_is_erased(tmp_path: Path) -> None:
    page = Image.new("RGB", (600, 600), (90, 160, 90))
    draw = ImageDraw.Draw(page)
    for x in range(0, 600, 9):  # textured artwork: not filled flat, so LaMa paints the mask
        draw.line((x, 0, x + 30, 600), fill=(60, 120, 60), width=3)
    quad = turned(300, 300, 360, 60, 30)
    draw.polygon([tuple(p) for p in turned(300, 300, 300, 30, 30)], fill="black")  # the lettering, turned
    draw.rectangle((140, 340, 200, 370), fill="black")  # another text the bounds reach over
    page.save(tmp_path / "1.png")
    layout = build_layout(tmp_path)
    sfx = region("s", [0, 0, 1, 1], RegionKind.SFX)
    sfx = apply_ops(doc(sfx), [RegionUpdate(id="s", quad=quad)], 600, 600).regions[0]
    assert sfx.text_box[0] < 140 and sfx.text_box[3] > 370, "the bounds hold the other text"
    canvas, _report = clean_chapter(layout, [sfx], lambda: FakeLama(), force=True)
    out = canvas.images[0]
    assert (out[355, 150:190] < 30).all(), "outside the turned box nothing changed"
    assert (out[300, 280:320] > 40).all(), "the turned lettering is gone"


def test_ocr_reads_a_turned_box_level(tmp_path: Path) -> None:
    Image.new("RGB", (600, 600), "white").save(tmp_path / "1.png")
    reader = StripReader(build_layout(tmp_path))
    caption = region("c", [0, 0, 1, 1])
    caption = apply_ops(doc(caption), [RegionUpdate(id="c", quad=turned(300, 300, 300, 60, 40))], 600, 600).regions[0]
    crop = raw_crop(reader, caption)
    assert crop is not None and abs(crop.width - 316) <= 2 and abs(crop.height - 76) <= 2
