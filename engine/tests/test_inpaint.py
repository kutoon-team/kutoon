from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw

from kutoon_engine.inpaint.clean import clean_chapter, needs_clean
from kutoon_engine.schemas import RegionKind, RegionOrigin, ReviewRegion
from kutoon_engine.strip import build_layout


def _region(rid: str, kind: RegionKind, box: list[float], translation: str | None = "译文", **kw) -> ReviewRegion:
    return ReviewRegion(
        id=rid,
        kind=kind,
        origin=RegionOrigin.AUTO,
        bubble_box=box if kind is RegionKind.BUBBLE else None,
        text_box=[box[0] + 20, box[1] + 20, box[2] - 20, box[3] - 20] if kind is RegionKind.BUBBLE else box,
        score=0.9,
        translation=translation,
        **kw,
    )


class FakeLama:
    """Fills the hole with mid-grey so tests can see exactly which pixels LaMa was asked to change."""

    calls = 0

    def inpaint(self, image: np.ndarray, mask: np.ndarray) -> np.ndarray:
        FakeLama.calls += 1
        out = image.copy()
        out[mask > 0] = (128, 128, 128)
        return out


def test_scope_only_regions_that_get_new_text() -> None:
    assert needs_clean(_region("a", RegionKind.BUBBLE, [0, 0, 100, 100]))
    assert not needs_clean(_region("b", RegionKind.TEXT, [0, 0, 100, 100], translation=None))
    assert needs_clean(_region("c", RegionKind.SFX, [0, 0, 100, 100], translation=None))
    # A suggested SFX is its kind until confirmed: nothing to letter, nothing erased.
    assert not needs_clean(_region("h", RegionKind.TEXT, [0, 0, 100, 100], translation=None, sfx_hint=True))


def test_white_bubble_is_filled_and_art_text_goes_to_lama_across_slices(tmp_path: Path) -> None:
    # Two slices; a white "bubble" with black text in slice 1 and an SFX straddling the seam.
    top = Image.new("RGB", (400, 500), (90, 160, 90))
    draw = ImageDraw.Draw(top)
    draw.rectangle((50, 50, 350, 250), fill="white")
    draw.text((120, 130), "TEXT TEXT", fill="black")
    draw.rectangle((115, 125, 230, 150), outline="black")
    for x in range(0, 400, 9):  # textured artwork behind the SFX (a plain background is filled directly)
        draw.line((x, 300, x + 30, 500), fill=(60, 120, 60), width=3)
    top.save(tmp_path / "1.png")
    bottom = Image.new("RGB", (400, 500), (90, 160, 90))
    for x in range(0, 400, 9):
        ImageDraw.Draw(bottom).line((x, 0, x + 30, 200), fill=(60, 120, 60), width=3)
    bottom.save(tmp_path / "2.png")
    layout = build_layout(tmp_path)

    regions = [
        _region("bubble", RegionKind.BUBBLE, [50, 50, 350, 250]),
        _region("sfx", RegionKind.SFX, [100, 450, 300, 560]),
        _region("misdetection", RegionKind.TEXT, [10, 700, 60, 760], translation=None),
    ]
    FakeLama.calls = 0
    canvas, report = clean_chapter(layout, regions, lambda: FakeLama())
    assert (report.solid, report.inpainted) == (1, 1) and FakeLama.calls == 1

    slice1, slice2 = canvas.images[0], canvas.images[1]
    inner = slice1[75:225, 75:325]
    assert (inner > 245).all(), "bubble text erased with the bubble colour, no ghost pixels"
    assert tuple(slice1[480, 200]) == (128, 128, 128), "SFX part in slice 1 repaired"
    assert tuple(slice2[40, 200]) == (128, 128, 128), "SFX part in slice 2 repaired (cross-slice write-back)"
    assert tuple(slice2[230, 30]) == (90, 160, 90), "regions without a translation are never touched"

    # Erasing one box on request (right-click → erase only) erases it, translated or not.
    _forced, forced_report = clean_chapter(layout, [regions[2]], lambda: FakeLama(), force=True)
    assert forced_report.solid + forced_report.inpainted == 1

    written = canvas.save(tmp_path / ".comic_translate" / "clean")
    assert [p.name for p in written] == ["1.png", "2.png"]
    assert Image.open(written[1]).size == (400, 500)
    assert datetime.now(UTC)  # keep import


def test_brush_patch_inpaints_or_restores_and_undoes(tmp_path: Path) -> None:
    """Only touched slices are rewritten; each touch-up is backed up and can be undone."""
    from kutoon_engine.inpaint.patch import apply_patch, clean_path, history, undo_last
    from kutoon_engine.schemas import BrushStroke
    from kutoon_engine.strip import build_layout

    for i in (1, 2):
        Image.new("RGB", (200, 300), (200, 30, 30) if i == 1 else (30, 30, 200)).save(tmp_path / f"{i}.png")
    layout = build_layout(str(tmp_path))
    folder = tmp_path / "clean"
    folder.mkdir()
    for s in layout.slices:  # the "erased" images: white everywhere
        Image.new("RGB", (200, 300), "white").save(clean_path(folder, s.file))

    class FakeLama:
        def inpaint(self, image, mask):
            out = image.copy()
            out[mask > 0] = (10, 200, 10)
            return out

    stroke = [BrushStroke(points=[[100, 100], [120, 110]], radius=10)]
    assert apply_patch(layout, folder, "inpaint", stroke, FakeLama) == [0], "only the first slice is touched"
    patched = np.asarray(Image.open(clean_path(folder, "1.png")))
    assert tuple(patched[105, 110]) == (10, 200, 10) and tuple(patched[5, 5]) == (255, 255, 255)

    across = [BrushStroke(points=[[50, 290], [50, 310]], radius=8)]  # crosses the seam at y=300
    assert apply_patch(layout, folder, "restore", across, FakeLama) == [0, 1]
    assert tuple(np.asarray(Image.open(clean_path(folder, "1.png")))[295, 50]) == (200, 30, 30)
    assert tuple(np.asarray(Image.open(clean_path(folder, "2.png")))[5, 50]) == (30, 30, 200)
    assert len(history(folder)) == 2

    assert undo_last(folder)
    assert tuple(np.asarray(Image.open(clean_path(folder, "2.png")))[5, 50]) == (255, 255, 255), "restore undone"
    assert undo_last(folder) and not undo_last(folder)
    assert tuple(np.asarray(Image.open(clean_path(folder, "1.png")))[105, 110]) == (255, 255, 255)


def test_lettering_mask_covers_outlined_sfx_but_not_the_art_around() -> None:
    """A red SFX stroke with a white outline over striped artwork: only the lettering is masked."""
    import cv2

    from kutoon_engine.inpaint.masks import leftover, lettering_mask

    img = np.zeros((200, 300, 3), np.uint8)
    img[:] = (40, 40, 60)
    for x in range(0, 300, 12):  # hair-like lines across the box
        img[:, x : x + 2] = (10, 10, 10)
    cv2.line(img, (70, 150), (230, 50), (255, 255, 255), 26)  # outline
    cv2.line(img, (70, 150), (230, 50), (180, 20, 25), 14)  # red stroke
    box = (40, 30, 260, 170)
    mask = lettering_mask(img, box)
    assert mask is not None
    stroke = np.zeros(img.shape[:2], np.uint8)
    cv2.line(stroke, (70, 150), (230, 50), 255, 26)
    assert (mask[stroke > 0] > 0).mean() > 0.98, "the whole lettering, outline included"
    inside_box = np.zeros(img.shape[:2], bool)
    inside_box[30:170, 40:260] = True
    away = inside_box & (cv2.dilate(stroke, np.ones((3, 3), np.uint8), iterations=12) == 0)
    assert (mask[away] > 0).mean() < 0.1, "the artwork away from the letters stays"

    erased = img.copy()
    erased[mask > 0] = (40, 40, 60)
    assert leftover(img, erased, mask, box) <= 0.01
    assert leftover(img, img, mask, box) > 0.5, "nothing erased: the lettering is still there"


def test_light_background_lettering_masks_the_letters_not_the_box() -> None:
    """Teal-outlined SFX with a white dotted fill over pale artwork (作品W4 第1话 #15): the
    white is background, not an outline, so only the coloured strokes and their fill are masked
    instead of the whole box (which LaMa then smeared into a blur)."""
    import cv2

    from kutoon_engine.inpaint.masks import leftover_ghost, lettering_mask_info

    img = np.zeros((240, 300, 3), np.uint8)
    img[:] = (238, 236, 246)  # pale lavender background
    for y in range(30, 220, 18):  # light hair strands beside the letter that must survive
        cv2.line(img, (45, y), (75, y + 10), (190, 180, 200), 3)
    cv2.line(img, (90, 190), (210, 50), (60, 140, 160), 34)  # teal letter outline
    cv2.line(img, (90, 190), (210, 50), (250, 252, 252), 18)  # white fill inside it
    for t in np.linspace(0, 1, 25):  # the dots of the fill
        x, y = int(90 + 120 * t), int(190 - 140 * t)
        cv2.circle(img, (x, y), 2, (150, 200, 210), -1)
    box = (40, 20, 260, 220)
    mask, mode = lettering_mask_info(img, box)
    assert mask is not None and mode == "fill"
    letter = np.zeros(img.shape[:2], np.uint8)
    cv2.line(letter, (90, 190), (210, 50), 255, 34)
    assert (mask[letter > 0] > 0).mean() > 0.98, "outline and fill both erased"
    inside = np.zeros(img.shape[:2], bool)
    inside[20:220, 40:260] = True
    away = inside & (cv2.dilate(letter, np.ones((3, 3), np.uint8), iterations=25) == 0)
    assert (mask[away] > 0).mean() < 0.05, "the light artwork away from the letters is kept"

    ghost = img.copy()
    ghost[letter > 0] = (200, 225, 232)  # a pale teal shadow of the letters left behind
    assert leftover_ghost(img, ghost, box) > 0.2
    clean = img.copy()
    clean[letter > 0] = (238, 236, 246)
    assert leftover_ghost(img, clean, box) < 0.05


def test_dark_shaded_red_lettering_keeps_the_outline_mask() -> None:
    """Red SFX with a white outline and a dark shadow on light skin (作品W1 第01话): the coloured
    stroke mask would leave the dark shadow behind, so the white-outline mask stays in charge."""
    import cv2

    from kutoon_engine.inpaint.masks import lettering_mask_info

    img = np.zeros((200, 300, 3), np.uint8)
    img[:] = (245, 225, 220)  # light skin
    cv2.line(img, (60, 150), (240, 50), (255, 255, 255), 30)  # white outline
    cv2.line(img, (64, 154), (244, 54), (40, 10, 15), 16)  # dark shadow
    cv2.line(img, (60, 150), (240, 50), (190, 20, 30), 12)  # red stroke
    _mask, mode = lettering_mask_info(img, (30, 20, 270, 180))
    assert mode == "outline", "not switched to the stroke mask, which would miss the dark shadow"


class FakeEraser:
    """Stands in for the generative model: paints the redraw window flat grey-blue."""

    calls = 0

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def erase(self, image, mask, box, letters=None, container=False):
        from kutoon_engine.inpaint.generative import Erased, paste

        FakeEraser.calls += 1
        if self.fail:
            raise RuntimeError("model crashed")
        drawn = np.zeros_like(image)
        drawn[:] = (90, 160, 90)  # the artwork's own colour: no lettering left
        out, touched = paste(image, drawn, mask, (0, 0, image.shape[1], image.shape[0]))
        return Erased(out, touched, mask)


def _sfx_page(tmp_path: Path):
    page = Image.new("RGB", (400, 600), (90, 160, 90))
    draw = ImageDraw.Draw(page)
    draw.rectangle((50, 50, 350, 200), fill="white")  # a bubble with text
    draw.text((120, 120), "TEXT", fill="black")
    for x in range(0, 400, 9):  # textured artwork (a plain background would be filled directly)
        draw.line((x, 280, x + 30, 480), fill=(60, 120, 60), width=3)
    draw.line((120, 420, 280, 330), fill=(200, 20, 30), width=14)  # a red SFX stroke on the art
    page.save(tmp_path / "1.png")
    layout = build_layout(tmp_path)
    regions = [
        _region("bubble", RegionKind.BUBBLE, [50, 50, 350, 200]),
        _region("sfx", RegionKind.SFX, [100, 310, 300, 440]),
    ]
    return layout, regions


def test_lettering_on_art_is_redrawn_by_the_generative_model(tmp_path: Path) -> None:
    """The generative eraser handles SFX on the artwork; bubbles keep the solid fill; LaMa is not
    even loaded when the redraw is clean."""
    layout, regions = _sfx_page(tmp_path)
    FakeEraser.calls = FakeLama.calls = 0
    lama_loaded = []
    canvas, report = clean_chapter(
        layout, regions, lambda: lama_loaded.append(1) or FakeLama(), eraser_factory=lambda: FakeEraser()
    )
    assert (report.solid, report.inpainted, report.generated) == (1, 1, 1)
    assert FakeEraser.calls == 1 and not lama_loaded
    stroke = canvas.images[0][360:400, 180:220]
    assert (np.abs(stroke.astype(int) - (90, 160, 90)).max(axis=2) < 6).mean() > 0.95, "red stroke gone"


def test_generative_failure_falls_back_to_lama(tmp_path: Path) -> None:
    layout, regions = _sfx_page(tmp_path)
    FakeEraser.calls = FakeLama.calls = 0
    _canvas, report = clean_chapter(layout, regions, lambda: FakeLama(), eraser_factory=lambda: FakeEraser(fail=True))
    assert report.generated == 0 and report.inpainted == 1 and FakeLama.calls >= 1


def test_generative_window_and_colour_match() -> None:
    from kutoon_engine.inpaint.generative import MIN_SIDE, GenerativeEraser, match_colours

    x0, y0, x1, y1 = GenerativeEraser.window((2000, 800), (300, 900, 400, 1000))
    assert x1 - x0 >= MIN_SIDE and y1 - y0 >= MIN_SIDE and x0 <= 300 and y1 >= 1000
    assert GenerativeEraser.window((200, 150), (10, 10, 100, 100)) == (0, 0, 150, 200), "clipped to the image"

    original = np.full((100, 100, 3), 120, np.uint8)
    drawn = np.full((100, 100, 3), 135, np.uint8)  # the model drifted 15 levels lighter
    hole = np.zeros((100, 100), bool)
    hole[40:60, 40:60] = True
    assert np.abs(match_colours(original, drawn, hole).astype(int) - 120).max() <= 1


def test_rejected_redraw_hints_lama_where_the_letters_are(tmp_path: Path) -> None:
    """A redraw the eraser rejects still shows where the letters are (dark parts the colour guess
    misses); LaMa then erases that whole area."""
    from kutoon_engine.inpaint.generative import Erased

    layout, regions = _sfx_page(tmp_path)
    seen = []

    class Hinting:
        def erase(self, image, mask, box, letters=None, container=False):
            hint = mask.copy()
            hint[box[1] : box[3], box[0] : box[2]] = 255  # "the letters fill the box"
            return Erased(None, None, hint)

    class RecordingLama(FakeLama):
        def inpaint(self, image, mask):
            seen.append(int((mask > 0).sum()))
            return super().inpaint(image, mask)

    _canvas, report = clean_chapter(layout, regions, lambda: RecordingLama(), eraser_factory=lambda: Hinting())
    assert report.generated == 0 and report.inpainted == 1
    sfx_box = (300 - 100) * (440 - 310)
    assert seen and seen[0] >= sfx_box, "LaMa got the hinted area, not just the red stroke"


def test_bubble_fill_follows_its_tint_without_ghosts(tmp_path: Path) -> None:
    """A slightly tinted bubble: the text is filled from the colour right around it, not one median
    colour that leaves faint letter-shaped blocks (1_1화 #69)."""
    page = Image.new("RGB", (400, 400), (150, 110, 70))
    draw = ImageDraw.Draw(page)
    draw.ellipse((10, 10, 390, 330), fill=(243, 246, 255), outline="black", width=4)
    for y in range(120, 220):  # a soft vertical gradient inside the bubble
        draw.line((60, y, 340, y), fill=(243 - (y - 120) // 20, 246 - (y - 120) // 25, 255))
    draw.text((140, 150), "TEXT TEXT", fill="black")
    page.save(tmp_path / "1.png")
    original = np.asarray(Image.open(tmp_path / "1.png").convert("RGB")).astype(int)
    layout = build_layout(tmp_path)
    region = _region("bubble", RegionKind.BUBBLE, [10, 10, 390, 330]).model_copy(
        update={"text_box": [110, 125, 290, 205]}
    )
    canvas, report = clean_chapter(layout, [region], lambda: FakeLama())
    out = canvas.images[0].astype(int)
    assert report.solid == 1
    above, below = original[146, 150], original[164, 150]  # the gradient just above / below the text
    text = out[149:161, 140:210]
    assert (np.abs(text - (above + below) / 2).max(axis=2) <= 4).all(), "filled along the gradient, no ghost"


def test_plain_fill_never_reaches_artwork_beside_the_text() -> None:
    """Dark marks in the box that sit on other artwork (handwriting on a window beside a bubble)
    are not part of the plain area's text and are left alone."""
    from kutoon_engine.inpaint.masks import glyph_mask, within_background

    img = np.full((200, 300, 3), 250, np.uint8)
    img[80:100, 60:120] = 20  # a glyph on the plain background
    img[120:200, 200:300] = (150, 110, 70)  # artwork in the box's corner, reaching its edge
    img[150:160, 230:270] = 0  # a dark mark on that artwork
    box = (20, 40, 280, 200)
    mask, background, _ = glyph_mask(img, box)
    kept = within_background(img, mask, box, background)
    assert (kept[85:95, 70:110] > 0).all(), "the glyph is still erased"
    assert not (kept[150:160, 230:270] > 0).any(), "the mark on the artwork is not"


def test_text_on_a_plain_background_is_filled_without_any_model(tmp_path: Path) -> None:
    """Credits on a white page (#154): without the generative eraser they are filled directly (no
    LaMa). With it, text outside bubbles goes to the eraser first: a flat box edge said nothing
    about the art inside (pink bokeh erased into a box, 作品W3作品W3 프롤로그 #8)."""
    page = Image.new("RGB", (400, 300), (252, 252, 250))
    draw = ImageDraw.Draw(page)
    draw.text((80, 120), "Art: SOMEONE  Story: OTHER", fill=(20, 20, 20))
    draw.text((80, 140), "Colour: THIRD", fill=(140, 90, 40))
    page.save(tmp_path / "1.png")
    layout = build_layout(tmp_path)
    credits = [_region("credits", RegionKind.TEXT, [60, 100, 340, 170])]
    used = []
    canvas, report = clean_chapter(layout, credits, lambda: used.append("lama") or FakeLama())
    assert report.solid == 1 and not used
    box = canvas.images[0][105:165, 65:335].astype(int)
    assert (np.abs(box - (252, 252, 250)).max(axis=2) <= 3).all()

    # With the eraser too: the page around the letters is smooth, so a fill is exact.
    FakeEraser.calls = 0
    _canvas, report = clean_chapter(layout, credits, lambda: FakeLama(), eraser_factory=lambda: FakeEraser())
    assert FakeEraser.calls == 0 and report.solid == 1


def test_text_with_a_wide_fading_glow_goes_to_the_eraser(tmp_path: Path) -> None:
    """A soft pink glow fading far past the letters (하아, 作品W3作品W3 프롤로그 #26) cannot be filled
    cleanly: a fill left pink blotches, so the generative eraser redraws it."""
    import cv2

    page = np.full((300, 400, 3), (236, 234, 226), np.float32)
    text = np.zeros((300, 400), np.uint8)
    cv2.putText(text, "TEXT", (120, 170), cv2.FONT_HERSHEY_SIMPLEX, 2.0, 255, 6)
    glow = cv2.GaussianBlur(cv2.dilate(text, np.ones((3, 3), np.uint8), iterations=3).astype(np.float32), (0, 0), 14)
    glow = (glow / glow.max())[..., None]
    page = page * (1 - 0.55 * glow) + np.array([250, 150, 170], np.float32) * 0.55 * glow  # pink glow
    page[text > 0] = (255, 250, 250)
    Image.fromarray(np.clip(page, 0, 255).astype(np.uint8)).save(tmp_path / "1.png")
    layout = build_layout(tmp_path)
    FakeEraser.calls = 0
    _canvas, report = clean_chapter(
        layout,
        [_region("t", RegionKind.TEXT, [110, 110, 290, 190])],
        lambda: FakeLama(),
        eraser_factory=lambda: FakeEraser(),
    )
    assert FakeEraser.calls == 1 and report.solid == 0


def test_textured_bubble_goes_to_the_eraser(tmp_path: Path) -> None:
    """A bubble whose inside is not plain (dark energy bubble, 作品W3作品W3 프롤로그 #6) is redrawn by
    the generative eraser instead of being smeared by LaMa."""
    import cv2

    page = np.zeros((400, 500, 3), np.uint8)
    page[:] = (40, 30, 50)
    for x in range(0, 500, 7):  # streaks inside the bubble
        cv2.line(page, (x, 0), (x + 60, 400), (90, 60, 140), 2)
    cv2.putText(page, "TEXT", (150, 220), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255), 6)
    Image.fromarray(page).save(tmp_path / "1.png")
    layout = build_layout(tmp_path)
    region = _region("b", RegionKind.BUBBLE, [20, 20, 480, 380]).model_copy(update={"text_box": [130, 150, 350, 240]})

    class BlendingEraser:
        """A plausible redraw: the white letters filled from the streaks around them."""

        calls = 0

        def erase(self, image, mask, box, letters=None, container=False):
            from kutoon_engine.inpaint.generative import Erased, paste

            BlendingEraser.calls += 1
            text = (image.min(axis=2) > 200).astype(np.uint8)
            text = cv2.dilate(text, np.ones((5, 5), np.uint8))
            drawn = cv2.inpaint(image, text, 5, cv2.INPAINT_TELEA)
            out, touched = paste(image, drawn, text * 255, (0, 0, image.shape[1], image.shape[0]))
            return Erased(out, touched, text * 255)

    _canvas, report = clean_chapter(layout, [region], lambda: FakeLama(), eraser_factory=lambda: BlendingEraser())
    assert BlendingEraser.calls == 1 and report.generated == 1 and report.solid == 0


def test_repaints_that_invent_a_shape_or_colours_are_rejected() -> None:
    """The model sometimes paints a coloured cloud where a title was (1_1화 #45/#153): a repaint
    far from the smear it started from, or in colours absent around the box, is not used."""
    from kutoon_engine.inpaint.generative import foreign

    smear = np.full((200, 300, 3), 245, np.uint8)
    area = np.zeros((200, 300), bool)
    area[50:150, 50:250] = True
    texture = smear.copy()
    texture[50:150:4, 50:250] = 225  # faint texture: colours found around the box
    cloud = smear.copy()
    cloud[60:140, 60:200] = (220, 90, 90)  # a pink cloud

    original = np.full((200, 300, 3), 245, np.uint8)
    original[0:20, :] = (200, 170, 60)  # gold ornament outside the box
    box = (50, 50, 250, 150)
    assert foreign(original, texture, area, box) is None
    assert foreign(original, cloud, area, box) is not None


def test_segmentation_mask_is_used_only_when_it_is_trustworthy() -> None:
    """The model's mask replaces the hand-made one when it finds enough text and the hand-made
    one over-reaches (or went by colour only); a model that found next to nothing is ignored."""
    from kutoon_engine.inpaint.segment import choose

    shape, box = (200, 200), (50, 50, 150, 150)
    hand_wide = np.zeros(shape, np.uint8)
    hand_wide[50:150, 50:150] = 255  # most of the box
    hand_tight = np.zeros(shape, np.uint8)
    hand_tight[80:120, 60:140] = 255  # 32% of the box
    model = np.zeros(shape, np.uint8)
    model[70:130, 60:140] = 255  # 48%: plenty of text
    missed = np.zeros(shape, np.uint8)
    missed[95:100, 95:100] = 255  # a speck: the model missed the letters

    assert choose(shape, box, hand_wide, "outline", model)[1] == "seg"
    assert choose(shape, box, hand_tight, "strokes", model)[1] == "seg", "colour-only guesses defer to the model"
    assert choose(shape, box, None, "strokes", model)[1] == "seg"
    assert choose(shape, box, hand_tight, "fill", model) == (hand_tight, "fill"), "a tight hand-made mask stays"
    assert choose(shape, box, hand_wide, "outline", missed) == (hand_wide, "outline")
    assert choose(shape, box, hand_wide, "outline", None) == (hand_wide, "outline")


def test_segmented_strokes_judge_the_redraw_but_lama_keeps_the_hand_made_mask(tmp_path: Path) -> None:
    """The segmentation model's tight strokes go to the generative eraser (to judge whether the
    letters were removed) but never become LaMa's mask: LaMa needs room around the letters'
    soft edges (tight masks left ghosts, 1_1화 #100/#102/#9)."""
    layout, regions = _sfx_page(tmp_path)
    got_letters, lama_masks = [], []

    class Segmenter:
        def mask(self, image, box):
            out = np.zeros(image.shape[:2], np.uint8)
            x0, y0, x1, y1 = box
            out[y0:y1, x0:x1] = 255  # plenty of text found
            return out

    class Rejecting:
        def erase(self, image, mask, box, letters=None, container=False):
            from kutoon_engine.inpaint.generative import Erased

            got_letters.append(letters)
            return Erased(None, None, None)

    class RecordingLama(FakeLama):
        def inpaint(self, image, mask):
            lama_masks.append(mask.copy())
            return super().inpaint(image, mask)

    clean_chapter(
        layout,
        regions,
        lambda: RecordingLama(),
        eraser_factory=lambda: Rejecting(),
        segmenter_factory=lambda: Segmenter(),
    )
    assert got_letters and got_letters[0] is not None, "the eraser judged with the segmented strokes"
    segmented = int((got_letters[0] > 0).sum())
    assert lama_masks and int((lama_masks[0] > 0).sum()) != segmented, "LaMa: the hand-made mask, not the model's"


def test_haloed_text_on_a_gradient_bubble_leaves_no_letter_shapes(tmp_path: Path) -> None:
    """Black letters with a white glow on a white-to-lavender bubble (作品W3作品W3 프롤로그 #7): the
    glow is erased with the letters and the fill follows the gradient (filling from the glow left
    white letter-shaped blobs)."""
    import cv2

    h, w = 400, 500
    page = np.zeros((h, w, 3), np.uint8)
    for y in range(h):  # vertical gradient: white at the top to lavender at the bottom
        t = y / (h - 1)
        page[y] = (int(250 - 30 * t), int(250 - 32 * t), int(255 - 10 * t))
    text = np.zeros((h, w), np.uint8)
    cv2.putText(text, "TEXT TEXT", (90, 210), cv2.FONT_HERSHEY_SIMPLEX, 2.0, 255, 9)
    glow = cv2.dilate(text, np.ones((3, 3), np.uint8), iterations=5) > 0
    page[glow] = (255, 255, 255)  # white halo
    page[text > 0] = (15, 15, 15)  # black letters
    Image.fromarray(page).save(tmp_path / "1.png")
    original = page.astype(int)
    layout = build_layout(tmp_path)
    region = _region("b", RegionKind.BUBBLE, [10, 10, 490, 390]).model_copy(update={"text_box": [60, 150, 440, 240]})
    canvas, report = clean_chapter(layout, [region], lambda: FakeLama())
    out = canvas.images[0].astype(int)
    assert report.solid == 1
    for y in (165, 190, 215):  # rows through the letters: the gradient's colour at that height
        expected = original[y, 20]
        assert np.abs(out[y, 90:420] - expected).max() <= 4, f"row {y} still shows the letters or the glow"


class RedSegmenter:
    """Stands in for the segmentation model: red pixels are text."""

    def probability(self, image):
        img = image.astype(int)
        return ((img[..., 0] > 150) & (img[..., 1] < 80)).astype(np.float32)

    def mask(self, image, box):
        return (self.probability(image) * 255).astype(np.uint8)


class KeepingEraser:
    """A generative redraw that changed nothing: the letters are still there."""

    def erase(self, image, mask, box, letters=None, container=False):
        from kutoon_engine.inpaint.generative import Erased

        return Erased(image.copy(), (mask > 0).astype(np.uint8) * 255, mask)


def test_a_redraw_that_kept_the_letters_escalates_to_lama(tmp_path: Path) -> None:
    """The checks, not the eraser's own verdict, decide: letters still found → the next method."""
    layout, regions = _sfx_page(tmp_path)
    FakeLama.calls = 0
    canvas, report = clean_chapter(
        layout,
        regions[1:],
        lambda: FakeLama(),
        eraser_factory=lambda: KeepingEraser(),
        segmenter_factory=lambda: RedSegmenter(),
    )
    assert report.escalated == 1 and report.generated == 0 and FakeLama.calls >= 1
    stroke = canvas.images[0][360:400, 180:220].astype(int)
    assert not ((stroke[..., 0] > 150) & (stroke[..., 1] < 80)).any(), "red stroke gone"


def test_a_region_no_method_erases_is_flagged(tmp_path: Path) -> None:
    class KeepingLama:
        def inpaint(self, image, mask):
            return image.copy()

    layout, regions = _sfx_page(tmp_path)
    _canvas, report = clean_chapter(
        layout,
        regions[1:],
        lambda: KeepingLama(),
        eraser_factory=lambda: KeepingEraser(),
        segmenter_factory=lambda: RedSegmenter(),
    )
    assert report.flagged == ["sfx"]


def test_order_tries_cheap_methods_first() -> None:
    from kutoon_engine.inpaint.clean import _order

    assert _order(True, True, True) == ["fill", "lama", "generative"]  # plain bubble
    assert _order(True, False, True) == ["fill", "generative", "lama"]  # text on smooth art
    assert _order(False, False, True) == ["generative", "lama"]  # textured
    assert _order(False, False, False) == ["lama"]


def test_paint_brush_fills_the_strokes_with_a_colour_and_can_be_undone(tmp_path: Path) -> None:
    from kutoon_engine.inpaint.patch import apply_patch, clean_path, undo_last
    from kutoon_engine.schemas import BrushStroke, CleanPatchRequest

    Image.new("RGB", (200, 300), (200, 30, 30)).save(tmp_path / "1.png")
    layout = build_layout(str(tmp_path))
    folder = tmp_path / "clean"
    folder.mkdir()
    Image.new("RGB", (200, 300), (250, 250, 250)).save(clean_path(folder, "1.png"))
    stroke = [BrushStroke(points=[[100, 100], [140, 100]], radius=8)]
    assert apply_patch(layout, folder, "paint", stroke, lambda: None, "#1E90FF") == [0]
    painted = np.asarray(Image.open(clean_path(folder, "1.png")))
    assert tuple(painted[100, 120]) == (30, 144, 255) and tuple(painted[10, 10]) == (250, 250, 250)
    assert undo_last(folder)
    assert tuple(np.asarray(Image.open(clean_path(folder, "1.png")))[100, 120]) == (250, 250, 250)
    with pytest.raises(ValueError):
        CleanPatchRequest(path="/x", mode="paint", strokes=stroke)


def test_restore_around_text_puts_the_artwork_back_but_not_the_letters(tmp_path: Path) -> None:
    """One click instead of brushing 'restore' around every letter."""
    from kutoon_engine.inpaint.patch import clean_path, restore_around_text, undo_last

    page = Image.new("RGB", (300, 300), (90, 160, 90))  # green artwork
    ImageDraw.Draw(page).rectangle((120, 130, 180, 170), fill=(20, 20, 20))  # the letters
    page.save(tmp_path / "1.png")
    layout = build_layout(str(tmp_path))
    folder = tmp_path / "clean"
    folder.mkdir()
    Image.new("RGB", (300, 300), (128, 128, 128)).save(clean_path(folder, "1.png"))  # a grey smear
    assert restore_around_text(layout, folder, [(80, 100, 220, 200)]) == [0]
    out = np.asarray(Image.open(clean_path(folder, "1.png")))
    assert tuple(out[105, 90]) == (90, 160, 90), "artwork in the box is the original again"
    assert tuple(out[150, 150]) == (128, 128, 128), "the letters stay erased"
    assert tuple(out[10, 10]) == (128, 128, 128), "outside the box: untouched"
    assert undo_last(folder)
    assert tuple(np.asarray(Image.open(clean_path(folder, "1.png")))[105, 90]) == (128, 128, 128)


def test_restore_around_text_does_nothing_without_letters(tmp_path: Path) -> None:
    from kutoon_engine.inpaint.patch import clean_path, restore_around_text

    Image.new("RGB", (200, 200), (90, 160, 90)).save(tmp_path / "1.png")
    folder = tmp_path / "clean"
    folder.mkdir()
    Image.new("RGB", (200, 200), (128, 128, 128)).save(clean_path(folder, "1.png"))
    assert restore_around_text(build_layout(str(tmp_path)), folder, [(50, 50, 150, 150)]) == []


def test_thin_letters_over_sky_and_sea_keep_the_sea_restorable(tmp_path: Path) -> None:
    """A hand-drawn SFX box over a sky and a sea (作品W2 1화 #11): the letters, tail included,
    stay erased; the textured sea around them comes back from the original."""
    from kutoon_engine.inpaint.patch import clean_path, ink_strokes, restore_around_text

    rng = np.random.default_rng(0)
    page = np.full((400, 300, 3), 225, np.uint8)  # sky
    import cv2

    waves = cv2.GaussianBlur(rng.normal(0, 1, (150, 300)).astype(np.float32), (0, 0), 3)
    page[250:] = np.clip(110 + waves / waves.std() * 25, 0, 255).astype(np.uint8)[..., None]  # sea
    img = Image.fromarray(page)
    draw = ImageDraw.Draw(img)
    draw.line((150, 40, 150, 330), fill=(10, 10, 10), width=8)  # a letter's long stroke into the sea
    draw.ellipse((100, 80, 130, 110), outline=(10, 10, 10), width=6)
    img.save(tmp_path / "1.png")
    original = np.asarray(img)
    strokes = ink_strokes(original, (40, 20, 260, 390))
    assert strokes[150, 150] and strokes[300, 150], "the stroke is lettering, over the sea too"
    assert not strokes[300:390, 40:120].any(), "the sea's texture is not"

    folder = tmp_path / "clean"
    folder.mkdir()
    Image.new("RGB", (300, 400), (128, 128, 128)).save(clean_path(folder, "1.png"))
    restore_around_text(build_layout(str(tmp_path)), folder, [(40, 20, 260, 390)])
    out = np.asarray(Image.open(clean_path(folder, "1.png")))
    assert (out[300:390, 40:120] == original[300:390, 40:120]).all(), "the sea comes back"
    assert tuple(out[200, 150]) == (128, 128, 128), "the letter stays erased"


def test_smart_erase_finds_the_letters_inside_a_rough_paint(tmp_path: Path) -> None:
    """智能去字: a rough stroke over a black letter erases the letter (its soft edge too) and
    leaves a bird the brush only grazed (16.webp)."""
    import cv2

    from kutoon_engine.inpaint.patch import smart_mask

    page = np.full((300, 400, 3), 225, np.uint8)
    cv2.line(page, (60, 150), (300, 160), (10, 10, 10), 14)  # the letter's stroke
    page = cv2.GaussianBlur(page, (0, 0), 2)  # soft edge
    cv2.circle(page, (340, 100), 12, (90, 90, 90), -1)  # a bird near the paint
    painted = np.zeros((300, 400), np.uint8)
    cv2.line(painted, (70, 150), (290, 160), 1, 30)  # rough, not covering the ends
    cv2.circle(painted, (318, 100), 12, 1, -1)  # grazes the bird
    m = smart_mask(page, painted)
    assert m[155, 62] and m[158, 298], "the whole stroke, ends included"
    assert m[146, 180], "its soft edge"
    assert not m[100, 345], "the grazed bird stays"


def test_translucent_letters_are_unblended_not_repainted() -> None:
    """A grey letter face laid over artwork with a dark outline: the artwork under the face comes
    back (unblended), only the outline is repaired (14.webp)."""
    import cv2

    from kutoon_engine.inpaint.translucent import looks_translucent, separate

    rng = np.random.default_rng(0)
    art = np.clip(cv2.GaussianBlur(rng.normal(110, 40, (240, 320)).astype(np.float32), (0, 0), 2), 0, 255)
    art = np.repeat(art[..., None], 3, axis=2)
    face = np.zeros((240, 320), np.uint8)
    cv2.rectangle(face, (60, 105), (260, 131), 1, -1)  # a stroke as wide as real letters (~26 px)
    cv2.rectangle(face, (60, 60), (86, 180), 1, -1)
    k, b = 0.4, 0.6 * 200
    image = art.copy()
    image[face > 0] = k * art[face > 0] + b  # translucent grey face
    edge = (cv2.dilate(face, np.ones((3, 3), np.uint8), iterations=5) > 0) & (face == 0)
    image[edge] = 20  # dark outline
    image = image.astype(np.uint8)
    paint = cv2.dilate(face, np.ones((3, 3), np.uint8), iterations=12)
    assert looks_translucent(image, paint)
    sep = separate(image, paint)
    inner = (cv2.erode(face, np.ones((3, 3), np.uint8), iterations=4) > 0) & ~sep.repair
    error = np.abs(sep.unblended[inner].astype(np.float32) - art[inner]).mean()
    assert error < 15, "the artwork under the letter face is back"
    assert sep.repair[edge].mean() > 0.9, "the outline is repaired"


def test_regions_set_to_nano_banana_use_the_image_model(tmp_path: Path) -> None:
    """A person chose Nano Banana for one region: it is erased by the image model, the others by
    the usual cascade; a failing call falls back to the cascade."""
    page = Image.new("RGB", (400, 400), (90, 160, 90))
    draw = ImageDraw.Draw(page)
    draw.rectangle((100, 100, 300, 160), fill=(240, 240, 240))
    page.save(tmp_path / "1.png")
    layout = build_layout(tmp_path)

    class Banana:
        calls = 0

        def erase_text(self, image, prompt=None):
            Banana.calls += 1
            return Image.new("RGB", (image.width * 2, image.height * 2), (90, 160, 90))  # bigger, like the model

    region = _region("t", RegionKind.TEXT, [110, 110, 290, 150]).model_copy(update={"clean_method": "nano_banana"})
    canvas, report = clean_chapter(layout, [region], lambda: FakeLama(), nano_factory=lambda: Banana())
    assert Banana.calls == 1 and report.generated == 1
    assert (np.abs(canvas.images[0][130, 200].astype(int) - (90, 160, 90)) < 8).all(), "the text box redrawn"

    class Broken:
        def erase_text(self, image, prompt=None):
            raise RuntimeError("quota")

    FakeLama.calls = 0
    _canvas, report = clean_chapter(layout, [region], lambda: FakeLama(), nano_factory=lambda: Broken())
    assert report.generated == 0 and report.inpainted + report.solid == 1, "fell back to the usual erase"


def test_nano_keeps_blank_paper_blank() -> None:
    """A white gutter stays paper (the model invents a picture there); bright skin crossed by
    fine dark lines is not paper."""
    import cv2

    from kutoon_engine.inpaint.nano import paper

    crop = np.full((200, 300, 3), 255, np.uint8)
    cv2.rectangle(crop, (20, 20), (120, 60), (150, 150, 150), 6)  # outlined letter on the gutter
    crop[100:, :] = (240, 236, 238)
    for x in range(0, 300, 6):
        cv2.line(crop, (x, 100), (x + 30, 199), (60, 50, 50), 2)  # fine hair over bright skin
    blank, colour = paper(crop)
    assert blank[40, 70] and (colour[23, 70] >= 250).all(), "the outline on the gutter closes to paper"
    assert not blank[150:].any(), "hair over skin is not paper"


def test_only_regions_set_to_nano_banana_leave_the_usual_erase(tmp_path: Path) -> None:
    """Sound effects and text erase as before by default, even with Gemini configured; only a
    region a person switched goes to the image model."""
    page = Image.new("RGB", (400, 600), (90, 160, 90))
    draw = ImageDraw.Draw(page)
    for y in (100, 300, 500):
        draw.rectangle((100, y - 30, 300, y + 30), fill=(240, 240, 240))
    page.save(tmp_path / "1.png")
    layout = build_layout(tmp_path)

    boxes: list[tuple[int, int]] = []

    class Banana:
        def erase_text(self, image, prompt=None):
            boxes.append(image.size)
            return Image.new("RGB", image.size, (90, 160, 90))

    regions = [
        _region("s", RegionKind.SFX, [110, 80, 290, 120]),
        _region("t", RegionKind.TEXT, [110, 280, 290, 320]),
        _region("n", RegionKind.SFX, [110, 480, 290, 520]).model_copy(update={"clean_method": "nano_banana"}),
    ]
    _canvas, report = clean_chapter(layout, regions, lambda: FakeLama(), nano_factory=lambda: Banana())
    assert len(boxes) == 1, "only the region set to Nano Banana"
    assert report.generated == 1 and report.inpainted + report.solid == 3  # generated ⊂ inpainted


def test_nano_banana_writing_new_text_is_retried_then_left_to_the_usual_erase(tmp_path: Path) -> None:
    """The image model letters a bubble it emptied: the check sees text where there was none, asks
    once more with the no-text reminder, then hands the region to the usual erase (flagged)."""
    page = Image.new("RGB", (400, 400), (230, 230, 230))
    draw = ImageDraw.Draw(page)
    for x in range(140, 260, 30):
        draw.rectangle((x, 180, x + 14, 214), fill=(20, 20, 20))  # the letters
    page.save(tmp_path / "1.png")
    layout = build_layout(tmp_path)

    class Segmenter:  # letters = dark pixels
        def probability(self, patch):
            return (np.asarray(patch).mean(axis=2) < 100).astype(np.float32)

    prompts: list[str] = []

    class Scribbler:  # erases the letters, then writes new ones lower in the bubble
        def __init__(self, scribble: bool) -> None:
            self.scribble = scribble

        def erase_text(self, image, prompt=None):
            prompts.append(prompt or "")
            out = Image.new("RGB", image.size, (230, 230, 230))
            if self.scribble:
                ImageDraw.Draw(out).rectangle(
                    (image.width // 2 - 60, image.height // 2 + 25, image.width // 2 + 60, image.height // 2 + 45),
                    fill=(15, 15, 15),
                )
            return out

    region = _region("t", RegionKind.TEXT, [120, 160, 280, 240]).model_copy(update={"clean_method": "nano_banana"})
    _canvas, report = clean_chapter(
        layout, [region], lambda: FakeLama(), None, None, lambda: Segmenter(), lambda: Scribbler(True)
    )
    assert len(prompts) == 2 and "previous attempt wrote new text" in prompts[1]
    assert report.flagged == ["t"] and report.generated == 0, "the usual erase took over"

    prompts.clear()
    _canvas, report = clean_chapter(
        layout, [region], lambda: FakeLama(), None, None, lambda: Segmenter(), lambda: Scribbler(False)
    )
    assert len(prompts) == 1 and report.generated == 1 and not report.flagged


def test_smart_erase_uses_nano_banana_and_changes_nothing_when_it_writes_text(tmp_path: Path) -> None:
    """智能去字 is Nano Banana: only the painted pixels come from its answer; an answer that
    writes new text in the emptied bubble is asked once more, then nothing changes."""
    import pytest

    from kutoon_engine.inpaint.patch import NanoRejected, apply_patch, clean_path, history
    from kutoon_engine.schemas import BrushStroke

    page = Image.new("RGB", (400, 400), (235, 235, 235))  # a plain bubble
    draw = ImageDraw.Draw(page)
    for x in range(140, 260, 30):
        draw.rectangle((x, 180, x + 14, 214), fill=(20, 20, 20))  # the letters
    draw.rectangle((20, 20, 60, 60), fill=(200, 30, 30))  # something far from the paint
    page.save(tmp_path / "1.png")
    layout = build_layout(str(tmp_path))
    folder = tmp_path / "clean"
    folder.mkdir()
    page.save(clean_path(folder, "1.png"))  # not erased yet

    def letters(patch):  # the segmentation model: dark pixels
        return (np.asarray(patch).mean(axis=2) < 100).astype(np.float32)

    prompts: list[str] = []

    class Nano:
        def __init__(self, scribble: bool) -> None:
            self.scribble = scribble

        def erase_text(self, image, prompt=None):
            prompts.append(prompt or "")
            out = Image.new("RGB", image.size, (235, 235, 235))  # also wipes the red square: never taken
            if self.scribble:
                w, h = image.size
                ImageDraw.Draw(out).rectangle((w // 2 - 45, h // 2 - 6, w // 2 + 45, h // 2 + 8), fill=(15, 15, 15))
            return out

    stroke = [BrushStroke(points=[(140, 197), (270, 197)], radius=30)]
    with pytest.raises(NanoRejected):
        apply_patch(layout, folder, "smart", stroke, lambda: None, nano=Nano(True), probability=letters)
    assert len(prompts) == 2 and "previous attempt wrote new text" in prompts[1]
    assert np.array_equal(np.asarray(Image.open(clean_path(folder, "1.png"))), np.asarray(page)), "nothing changed"
    assert not history(folder)

    assert apply_patch(layout, folder, "smart", stroke, lambda: None, nano=Nano(False), probability=letters) == [0]
    clean = np.asarray(Image.open(clean_path(folder, "1.png")).convert("RGB"))
    assert (clean[197, 147] > 200).all(), "the letters are gone"
    assert (clean[40, 40] == (200, 30, 30)).all(), "outside the paint the redraw is not taken"


def test_glow_lettering_is_found_by_its_colour_and_the_rest_kept() -> None:
    """Magenta strokes with a lilac glow over a beige background: the letters and glow go, a brown
    outline under the glow and a pink patch away from the strokes stay (뷰르르륵, 8화)."""
    import cv2

    from kutoon_engine.inpaint.glow import NoGlow, glow_erase

    page = np.full((500, 300, 3), (238, 220, 200), np.uint8)  # beige
    glow = np.zeros((500, 300), np.float32)
    cv2.line(glow, (150, 60), (150, 300), 1.0, 30)
    glow = cv2.GaussianBlur(glow, (0, 0), 8)
    lilac = np.array([235, 170, 230], np.float32)
    page = (page * (1 - glow[..., None] * 0.7) + lilac * glow[..., None] * 0.7).astype(np.uint8)
    cv2.line(page, (150, 60), (150, 300), (170, 60, 140), 8)  # the magenta stroke
    cv2.line(page, (100, 380), (200, 380), (90, 60, 40), 3)  # brown line art, away
    cv2.circle(page, (60, 440), 18, (240, 180, 170), -1)  # pink skin, away from the strokes

    class Lama:
        def inpaint(self, image, mask):
            out = image.copy()
            out[mask > 0] = (238, 220, 200)
            return out

    result, _mask = glow_erase(page, (40, 30, 260, 470), Lama())
    assert np.abs(result[180, 150].astype(int) - (238, 220, 200)).max() < 25, "stroke and glow gone"
    assert (result[380, 150] == page[380, 150]).all(), "line art kept"
    assert (result[440, 60] == page[440, 60]).all(), "pink skin away from the letters kept"

    plain = np.full((200, 200, 3), (238, 220, 200), np.uint8)
    with pytest.raises(NoGlow):
        glow_erase(plain, (20, 20, 180, 180), Lama())


def test_neon_lettering_white_core_and_halo_are_removed() -> None:
    """White strokes in a pink halo over dark cloth (불끈, 8화): the cores and the halo go."""
    import cv2

    from kutoon_engine.inpaint.glow import neon_cores, neon_erase

    page = np.full((300, 300, 3), (45, 45, 55), np.uint8)
    halo = np.zeros((300, 300), np.float32)
    cv2.line(halo, (80, 150), (220, 150), 1.0, 20)
    halo = cv2.GaussianBlur(halo, (0, 0), 7)
    pink = np.array([230, 90, 170], np.float32)
    page = (page * (1 - halo[..., None] * 0.8) + pink * halo[..., None] * 0.8).astype(np.uint8)
    cv2.line(page, (80, 150), (220, 150), (250, 248, 250), 12)  # the white core

    class Lama:
        def inpaint(self, image, mask):
            out = image.copy()
            out[mask > 0] = (45, 45, 55)
            return out

    box = (40, 100, 260, 200)
    assert neon_cores(page, box) is not None
    result, _mask = neon_erase(page, box, Lama())
    assert np.abs(result[150, 150].astype(int) - (45, 45, 55)).max() < 20, "core gone"
    assert np.abs(result[165, 150].astype(int) - (45, 45, 55)).max() < 20, "halo gone"
    plain_white = np.full((300, 300, 3), (45, 45, 55), np.uint8)
    cv2.line(plain_white, (80, 150), (220, 150), (250, 250, 250), 12)  # white letters, no glow
    assert neon_cores(plain_white, box) is None


class _Page:
    """A page as SliceCanvas shows it to panel_borders (crop and layout only)."""

    def __init__(self, image: np.ndarray) -> None:
        self.image = image
        self.layout = type("L", (), {"width": image.shape[1], "height": image.shape[0]})()

    def crop(self, y0, y1, x0, x1):
        return self.image[y0:y1, x0:x1]


def test_text_rows_of_a_bubble_on_a_black_page_are_not_panel_borders() -> None:
    from kutoon_engine.inpaint.clean import panel_borders

    page = np.zeros((400, 1000, 3), np.uint8)  # black page (第01话 p.2)
    cv2.ellipse(page, (740, 200), (235, 150), 0, 0, 360, (255, 255, 255), -1)
    for y in (160, 200, 240):  # three lines of letters: dark rows inside the bubble
        page[y : y + 8, 570:910] = 0
        page[y : y + 8, 570:910:6] = 255
    assert panel_borders(_Page(page), (560, 90, 920, 310)) == []


def test_a_real_panel_border_through_the_box_is_found() -> None:
    from kutoon_engine.inpaint.clean import panel_borders

    page = np.full((400, 1000, 3), 255, np.uint8)
    page[200:204] = 0  # a 4 px border across the page
    page[150:250, 400:600] = np.where(np.arange(200) % 7 < 3, 0, 255)[None, :, None]  # letters over it
    page[200:204, 400:600] = 0
    assert panel_borders(_Page(page), (380, 140, 620, 260)) == [(200, 204)]


def test_what_ocr_read_is_erased_before_any_translation() -> None:
    """去字 right after 识别: a region with only its source text is erased."""
    from kutoon_engine.inpaint.clean import needs_clean
    from kutoon_engine.schemas import RegionKind, RegionOrigin, ReviewRegion

    region = ReviewRegion(
        id="r", kind=RegionKind.BUBBLE, origin=RegionOrigin.AUTO, bubble_box=[0, 0, 9, 9], text_box=None, score=0.9
    )
    assert not needs_clean(region), "nothing read"
    assert needs_clean(region.model_copy(update={"source_text": "안녕"}))


def test_a_white_bubble_whose_box_runs_into_the_picture_is_filled_white(tmp_path: Path) -> None:
    """A bubble open at the top of a panel (E06 #20/#23): its text box reaches the painting below,
    which made the background "not plain" and the bubble was repainted with the picture. The
    letters the paper surrounds are filled white; the painting is left as it was."""
    import cv2

    h, w = 400, 500
    rng = np.random.default_rng(3)
    page = np.full((h, w, 3), 255, np.uint8)
    art = rng.integers(60, 200, (h, w, 3), dtype=np.uint8)
    page[260:] = art[260:]  # the painting under the bubble
    text = np.zeros((h, w), np.uint8)
    cv2.putText(text, "TEXT", (130, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.0, 255, 8)
    page[text > 0] = (20, 20, 20)
    Image.fromarray(page).save(tmp_path / "1.png")
    layout = build_layout(tmp_path)
    region = _region("b", RegionKind.BUBBLE, [40, 60, 460, 300]).model_copy(update={"text_box": [80, 120, 420, 290]})
    canvas, report = clean_chapter(layout, [region], lambda: FakeLama())
    out = canvas.images[0]
    assert report.solid == 1, "filled white, not repainted"
    assert (out[100:240, 100:400] >= 250).all(), "the letters are gone, the paper white"
    assert (out[275:] == page[275:]).all(), "the painting under the bubble untouched"
