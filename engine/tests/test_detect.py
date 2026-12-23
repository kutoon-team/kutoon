from __future__ import annotations

import itertools
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from kutoon_engine.detect import Detection, RegionClass, TilingConfig, detect_strip, plan_tiles, postfilter
from kutoon_engine.detect.tiling import merge_detections
from kutoon_engine.strip import StripReader, build_layout

B, TB, TF = RegionClass.BUBBLE, RegionClass.TEXT_BUBBLE, RegionClass.TEXT_FREE


@pytest.mark.parametrize(("height", "tile", "overlap"), [(150_849, 1000, 0.5), (2500, 1000, 0.5), (1001, 1000, 0.3)])
def test_plan_tiles_covers_strip_with_requested_overlap(height: int, tile: int, overlap: float) -> None:
    bands = plan_tiles(height, tile, overlap)
    assert bands[0][0] == 0 and bands[-1][1] == height
    assert all(y1 - y0 == tile for y0, y1 in bands)
    assert all(b[0] - a[0] <= tile * (1 - overlap) + 1 for a, b in itertools.pairwise(bands))


def test_plan_tiles_short_strip_is_one_band() -> None:
    assert plan_tiles(600, 1000, 0.5) == [(0, 600)]


def test_merge_is_per_class_and_drops_contained_duplicates() -> None:
    dets = [
        Detection(B, 0.9, (0, 0, 100, 100)),
        Detection(B, 0.5, (2, 2, 98, 98)),  # duplicate bubble
        Detection(TB, 0.8, (10, 10, 90, 90)),  # same place, other class: kept
        Detection(B, 0.6, (300, 0, 400, 50)),
    ]
    merged = merge_detections(dets, nms_iou=0.5, nms_contain=0.85)
    assert sorted((d.label, d.score) for d in merged) == [(B, 0.6), (B, 0.9), (TB, 0.8)]
    assert [d.box[1] for d in merged] == sorted(d.box[1] for d in merged), "output is in reading order"


class FakeDetector:
    """Reports fixed strip-space objects in whatever part falls inside each tile, like a real model would."""

    def __init__(self, objects: list[tuple[RegionClass, tuple[float, float, float, float]]], tile_starts: list[int]):
        self.objects = objects
        self.starts = iter(tile_starts)

    def detect(self, images: list[Image.Image], min_score: float = 0.0) -> list[list[Detection]]:
        out = []
        for image in images:
            y0 = next(self.starts)
            y1 = y0 + image.height
            dets = []
            for label, (ox0, oy0, ox1, oy1) in self.objects:
                top, bottom = max(oy0, y0), min(oy1, y1)
                if bottom > top:
                    dets.append(Detection(label, 0.9, (ox0, top - y0, ox1, bottom - y0)))
            out.append(dets)
        return out


def _strip(tmp_path: Path, height: int, width: int = 400) -> StripReader:
    Image.new("RGB", (width, height), "white").save(tmp_path / "1.png")
    return StripReader(build_layout(tmp_path))


def test_detect_strip_keeps_one_whole_copy_of_regions_cut_by_tiles(tmp_path: Path) -> None:
    reader = _strip(tmp_path, 1600)  # tiles of 400 with 50% overlap: starts 0,200,...,1200
    starts = [y0 for y0, _ in plan_tiles(1600, 400, 0.5)]
    objects = [(TB, (50.0, 350.0, 200.0, 450.0)), (B, (20.0, 700.0, 380.0, 1400.0))]  # small text + tall bubble
    dets = detect_strip(reader, FakeDetector(objects, starts), TilingConfig(batch=1))

    texts = [d for d in dets if d.label is TB]
    assert [d.box for d in texts] == [(50.0, 350.0, 200.0, 450.0)], "truncated copies must be dropped"
    bubbles = [d for d in dets if d.label is B]
    assert bubbles, "a bubble taller than the overlap must not vanish"
    assert min(d.box[1] for d in bubbles) <= 700 and max(d.box[3] for d in bubbles) >= 1400


def test_tall_free_text_touching_edges_is_dropped(tmp_path: Path) -> None:
    reader = _strip(tmp_path, 1600)
    starts = [y0 for y0, _ in plan_tiles(1600, 400, 0.5)]
    dets = detect_strip(reader, FakeDetector([(TF, (0.0, 300.0, 120.0, 1300.0))], starts), TilingConfig(batch=1))
    assert all(d.label is not TF or d.box[3] - d.box[1] < 1000 for d in dets)


def test_postfilter_rules(tmp_path: Path) -> None:
    image = Image.new("RGB", (400, 600), "black")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 300, 400, 600), fill="white")
    for x in range(20, 380, 24):  # glyph-like strokes in the lower half
        draw.rectangle((x, 400, x + 10, 440), fill="black")
    image.save(tmp_path / "1.png")
    reader = StripReader(build_layout(tmp_path))

    textured = (10.0, 380.0, 390.0, 460.0)
    dets = [
        Detection(TB, 0.16, textured),  # low score but inside a bubble: kept
        Detection(TF, 0.25, textured),  # free text below its 0.3 threshold: dropped
        Detection(TF, 0.5, textured),  # kept
        Detection(TF, 0.9, (10.0, 20.0, 390.0, 200.0)),  # solid black: no glyphs possible
        Detection(TF, 0.9, (0.0, 300.0, 20.0, 590.0)),  # thin vertical edge strip
        Detection(B, 0.2, (0.0, 300.0, 400.0, 600.0)),  # bubble below 0.3
    ]
    kept = postfilter(dets, reader)
    assert [(d.label, d.score) for d in kept] == [(TB, 0.16), (TF, 0.5)]


# -- grouping -------------------------------------------------------------------


def test_text_pairs_with_the_bubble_that_covers_it_and_lines_merge() -> None:
    from kutoon_engine.detect import RegionKind, group_regions

    dets = [
        Detection(B, 0.9, (100, 100, 400, 300)),
        Detection(TB, 0.8, (150, 150, 350, 190)),  # two lines in the same bubble
        Detection(TB, 0.7, (160, 200, 340, 240)),
        Detection(TF, 0.6, (150, 150, 350, 190)),  # same glyphs also seen as free text: duplicate
    ]
    (region,) = group_regions(dets)
    assert region.kind is RegionKind.BUBBLE
    assert region.bubble_box == (100, 100, 400, 300)
    assert region.text_box == (150, 150, 350, 240)
    assert region.score == 0.9


def test_free_text_inside_a_bubble_is_that_bubbles_text() -> None:
    from kutoon_engine.detect import RegionKind, group_regions

    (region,) = group_regions([Detection(B, 0.9, (0, 0, 300, 200)), Detection(TF, 0.5, (50, 50, 250, 150))])
    assert region.kind is RegionKind.BUBBLE and region.text_box == (50, 50, 250, 150)


def test_an_sfx_over_a_bubbles_corner_stays_apart() -> None:
    from kutoon_engine.detect import RegionKind, group_regions

    dets = [
        Detection(B, 0.9, (0, 0, 600, 500)),
        Detection(TB, 0.8, (150, 150, 450, 350)),  # the dialogue
        Detection(TF, 0.6, (-20, -40, 130, 80)),  # 하아 drawn over the bubble's top-left corner
    ]
    bubble, sfx = sorted(group_regions(dets), key=lambda r: r.kind != RegionKind.BUBBLE)
    assert bubble.kind is RegionKind.BUBBLE and bubble.text_box == (150, 150, 450, 350)
    assert sfx.kind is RegionKind.FREE and sfx.text_box == (-20, -40, 130, 80)

    (alone,) = group_regions(dets[:1] + dets[2:])  # nothing else in the bubble: kept as before
    assert alone.kind is RegionKind.BUBBLE


def test_bubble_without_text_and_text_without_bubble() -> None:
    from kutoon_engine.detect import RegionKind, group_regions

    regions = group_regions([Detection(B, 0.9, (0, 0, 300, 200)), Detection(TB, 0.8, (0, 500, 200, 600))])
    empty, sfx = regions
    assert empty.kind is RegionKind.BUBBLE and empty.missing_text
    assert sfx.kind is RegionKind.FREE and sfx.bubble_box is None, "unbubbled 'bubble text' is free text (SFX)"


def test_reading_order_is_rows_top_down_then_left_to_right() -> None:
    from kutoon_engine.detect import group_regions

    dets = [
        Detection(TF, 0.9, (600, 110, 900, 190)),  # same row as the next one, but to the right
        Detection(TF, 0.9, (50, 100, 300, 200)),
        Detection(TF, 0.9, (300, 400, 600, 480)),
    ]
    assert [r.box[0] for r in group_regions(dets)] == [50, 600, 300]


def test_band_reads_are_identical_whatever_the_slicing(tmp_path: Path) -> None:
    """Cross-slice guarantee: detection sees the same pixels however the chapter was cut."""
    import random

    rng = random.Random(7)
    whole = Image.effect_noise((300, 2000), 80).convert("RGB")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    whole.save(tmp_path / "a" / "1.png")
    cuts = sorted(rng.sample(range(50, 1950), 9))
    for i, (y0, y1) in enumerate(itertools.pairwise([0, *cuts, 2000])):
        whole.crop((0, y0, 300, y1)).save(tmp_path / "b" / f"{i + 1}.png")
    one, many = StripReader(build_layout(tmp_path / "a")), StripReader(build_layout(tmp_path / "b"))
    assert len(many.layout.slices) == 10
    for _ in range(25):
        y0 = rng.randrange(0, 1900)
        y1 = rng.randrange(y0 + 1, 2001)
        assert one.crop(y0, y1).tobytes() == many.crop(y0, y1).tobytes()
