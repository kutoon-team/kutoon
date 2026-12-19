"""Style-free erase checks (`inpaint.verify`) and the regression set's comparison (`eval.clean_bench`)."""

from __future__ import annotations

import json

import numpy as np
from PIL import Image

from kutoon_engine.eval import clean_bench
from kutoon_engine.inpaint.verify import inspect
from kutoon_engine.schemas import RegionKind, RegionOrigin, ReviewRegion

BOX = (60, 60, 140, 100)


def _textured(seed: int = 0) -> np.ndarray:
    """A mid-grey picture with fine grain (artwork-like detail)."""
    rng = np.random.default_rng(seed)
    return np.clip(128 + rng.normal(0, 12, (160, 200, 1)), 0, 255).repeat(3, axis=2).astype(np.uint8)


def _lettered(image: np.ndarray) -> np.ndarray:
    out = image.copy()
    for x in range(70, 135, 14):  # five dark strokes inside the box
        out[66:94, x : x + 5] = 10
    return out


def _probability(image: np.ndarray) -> np.ndarray:
    """Stand-in for the segmentation model: very dark pixels are text."""
    return (image.mean(axis=2) < 40).astype(np.float32)


def test_untouched_letters_are_text_left():
    before = _lettered(_textured())
    v = inspect(before, before.copy(), BOX, _probability)
    assert v.text_left
    assert v.text > 0.9


def test_clean_erase_has_no_problem():
    picture = _textured()
    v = inspect(_lettered(picture), _textured(1), BOX, _probability)
    assert v.problems() == []
    assert v.moved < 20


def test_invented_blob_is_flagged():
    picture = _textured()
    after = picture.copy()
    after[64:96, 66:134] = (240, 90, 160)  # a pink blob where the letters were
    v = inspect(_lettered(picture), after, BOX, _probability)
    assert v.blob
    assert v.echo > 0.3  # the blob also stands out where the letters were


def test_letter_hint_stands_in_when_the_model_sees_nothing():
    before = _lettered(_textured())
    hint = (before.mean(axis=2) < 40).astype(np.uint8) * 255
    v = inspect(before, before.copy(), BOX, lambda im: np.zeros(im.shape[:2], np.float32), None, hint)
    assert v.letters == 0
    assert v.ghost_before > 2
    assert v.text_left  # by the letters' traces alone


def test_compare_reports_new_problems_and_jumps():
    ref = {"problems": ["blob"], "scores": {"stain": 50.0, "smear": 0.1}}
    now = {"problems": ["text_left"], "scores": {"stain": 10.0, "smear": 0.6}}
    worse, better = clean_bench.compare(now, ref)
    assert "text_left" in worse and any(w.startswith("smear") for w in worse)
    assert "blob" in better and any(b.startswith("stain") for b in better)


def test_cases_load_with_region_in_crop_coordinates(tmp_path):
    folder = tmp_path / "work__ch__r1"
    folder.mkdir()
    Image.fromarray(_textured()).save(folder / clean_bench.IMAGE_FILE)
    region = ReviewRegion(
        id="r1", kind=RegionKind.TEXT, origin=RegionOrigin.AUTO, bubble_box=None, text_box=list(BOX), score=0.9
    )
    meta = {"source": "work/ch", "style": "text/plain", "region": region.model_dump(mode="json", by_alias=True)}
    (folder / clean_bench.CASE_FILE).write_text(json.dumps(meta), encoding="utf-8")
    (case,) = clean_bench.load(tmp_path)
    assert case.box == BOX
    assert case.style == "text/plain"


def _white_with_ghost(level: int) -> tuple[np.ndarray, np.ndarray]:
    """A white bubble, and the same with the letters' area filled `level` grey levels too dark."""
    before = np.full((160, 200, 3), 255, np.uint8)
    for x in range(70, 135, 14):
        before[66:94, x : x + 5] = 20
    after = np.full_like(before, 255)
    for x in range(70, 135, 14):
        after[63:97, x - 3 : x + 8] = 255 - level
    return before, after


def test_faint_letter_blocks_on_a_plain_bubble_are_text_left():
    before, after = _white_with_ghost(3)
    v = inspect(before, after, BOX, _probability)
    assert v.text < 0.1  # the model no longer sees letters...
    assert v.plain and v.text_left  # ...but their blocks still show on the white


def test_clean_white_bubble_passes():
    before, after = _white_with_ghost(0)
    assert inspect(before, after, BOX, _probability).problems() == []


def test_surface_fill_ignores_the_letters_fringe():
    from kutoon_engine.inpaint.masks import surface_fill

    image = np.full((120, 160, 3), 255, np.uint8)
    hole = np.zeros((120, 160), np.uint8)
    hole[50:70, 60:100] = 1
    image[50:70, 60:100] = 30
    image[48:50, 58:102] = 246  # anti-aliased fringe the mask missed, in the fitting ring
    image[70:72, 58:102] = 246
    out = surface_fill(image, hole)
    assert out is not None
    assert out[50:70, 60:100].min() >= 254


def test_surface_fill_rounds_to_the_white():
    """A ring averaging 254.8 must fill 255, not 254 (truncation left letter blocks)."""
    from kutoon_engine.inpaint.masks import surface_fill

    image = np.full((120, 160, 3), 255, np.uint8)
    image[::5, ::1] = 254  # one row in five a level darker: mean 254.8
    hole = np.zeros((120, 160), np.uint8)
    hole[50:70, 60:100] = 1
    out = surface_fill(image, hole)
    assert out is not None
    assert out[50:70, 60:100].min() == 255


def test_a_smudge_where_the_letters_were_is_text_left():
    """LaMa's blurred letter shapes: no fine detail, no text for the model, but the area where the
    letters were still differs from the picture around it (1화 #87)."""
    import cv2

    picture = _textured()
    before = _lettered(picture)
    smudge = cv2.GaussianBlur(before, (0, 0), 6)
    after = picture.copy()
    after[60:100, 64:140] = smudge[60:100, 64:140]
    v = inspect(
        before, after, BOX, lambda im: np.zeros(im.shape[:2], np.float32), None, (before.mean(axis=2) < 40) * 255
    )
    assert v.text == 0 and v.echo > 0.3  # measured; not yet part of text_left


def test_a_good_erase_has_no_echo():
    picture = _textured()
    v = inspect(_lettered(picture), _textured(1), BOX, _probability)
    assert v.echo < 0.3


def test_recoloured_letters_keep_their_strokes():
    """A redraw that only recoloured the letters (1화 #3): the strokes' detail is unchanged."""
    before = _lettered(_textured())
    after = before.copy()
    after[66:94] = np.clip(after[66:94].astype(int) + np.array([60, 20, -10]), 0, 255).astype(np.uint8)
    hint = (before.mean(axis=2) < 40) * 255
    assert inspect(before, after, BOX, None, None, hint).same > 0.85
    assert inspect(before, _textured(1), BOX, None, None, hint).same < 0.5
