"""Brush touch-ups on the clean images: repair painted areas with LaMa, restore the original, or
paint them a colour (a flat background, a leftover stroke covered by hand).

Only the slices a stroke touches are rewritten. Each touch-up first copies those clean files
to `clean/.history/<n>/` (newest = highest n, at most HISTORY_LIMIT kept), so it can be undone.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from kutoon_engine.inpaint.clean import CONTEXT, SliceCanvas
from kutoon_engine.inpaint.lama import LamaInpainter
from kutoon_engine.schemas import BrushStroke, StripLayout

HISTORY_DIR = ".history"
HISTORY_LIMIT = 20


def clean_path(folder: Path, file: str) -> Path:
    return folder / (Path(file).stem + ".png")


class CleanCanvas(SliceCanvas):
    """Slices read from the clean folder (falling back to the original), written back selectively."""

    def __init__(self, layout: StripLayout, folder: Path) -> None:
        super().__init__(layout)
        self.folder = folder

    def slice_array(self, index: int) -> np.ndarray:
        if index not in self.images:
            path = clean_path(self.folder, self.layout.slices[index].file)
            if path.exists():
                with Image.open(path) as im:
                    self.images[index] = np.asarray(im.convert("RGB")).copy()
            else:
                return super().slice_array(index)
        return self.images[index]

    def touched(self, y0: int, y1: int) -> list[int]:
        return [i for i, s in enumerate(self.layout.slices) if s.offset_y < y1 and s.offset_y + s.strip_height > y0]

    def save_slices(self, indices: list[int]) -> None:
        for index in indices:
            target = clean_path(self.folder, self.layout.slices[index].file)
            Image.fromarray(self.slice_array(index)).save(target, optimize=False, compress_level=3)


def stroke_mask(strokes: list[BrushStroke], x0: int, y0: int, width: int, height: int) -> np.ndarray:
    """uint8 mask (255 = painted) of the strokes in the crop whose top-left is (x0, y0)."""
    image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(image)
    for stroke in strokes:
        r = stroke.radius
        pts = [(x - x0, y - y0) for x, y in stroke.points]
        if len(pts) > 1:
            draw.line(pts, fill=255, width=max(1, round(2 * r)), joint="curve")
        for px, py in pts:
            draw.ellipse((px - r, py - r, px + r, py + r), fill=255)
    return np.asarray(image).copy()


def bounds(strokes: list[BrushStroke], layout: StripLayout) -> tuple[int, int, int, int]:
    xs = [x for s in strokes for x, _ in s.points]
    ys = [y for s in strokes for _, y in s.points]
    r = max(s.radius for s in strokes)
    return (
        max(0, int(min(xs) - r) - 1),
        max(0, int(min(ys) - r) - 1),
        min(layout.width, int(max(xs) + r) + 2),
        min(layout.height, int(max(ys) + r) + 2),
    )


def history(folder: Path) -> list[Path]:
    root = folder / HISTORY_DIR
    if not root.exists():
        return []
    return sorted((p for p in root.iterdir() if p.is_dir() and p.name.isdigit()), key=lambda p: int(p.name))


def backup(folder: Path, files: list[Path]) -> None:
    entries = history(folder)
    target = folder / HISTORY_DIR / str(int(entries[-1].name) + 1 if entries else 1)
    target.mkdir(parents=True)
    for f in files:
        if f.exists():
            shutil.copy2(f, target / f.name)
    for old in history(folder)[:-HISTORY_LIMIT]:
        shutil.rmtree(old, ignore_errors=True)


def undo_last(folder: Path) -> bool:
    """Restores the files saved before the newest touch-up; False when there is nothing to undo."""
    entries = history(folder)
    if not entries:
        return False
    newest = entries[-1]
    for f in newest.iterdir():
        shutil.copy2(f, folder / f.name)
    shutil.rmtree(newest, ignore_errors=True)
    return True


def apply_patch(
    layout: StripLayout,
    folder: Path,
    mode: str,
    strokes: list[BrushStroke],
    lama_factory: Callable[[], LamaInpainter],
    color: str | None = None,
    translucent: bool | None = None,
    nano=None,
    probability=None,
) -> list[int]:
    """Applies the strokes; returns the indices of the slices rewritten. 智能去字 ("smart") goes to
    Nano Banana (`nano`, checked with the segmentation model's `probability`) when given."""
    canvas = CleanCanvas(layout, folder)
    x0, y0, x1, y1 = bounds(strokes, layout)
    if x1 <= x0 or y1 <= y0:
        return []
    if mode == "smart" and nano is not None:
        return _nano_smart(layout, folder, canvas, strokes, nano, probability)
    if mode == "restore":
        cx0, cy0, cx1, cy1 = x0, y0, x1, y1
        result = SliceCanvas(layout).crop(cy0, cy1, cx0, cx1)  # the untouched original
    elif mode == "paint":
        if color is None:
            raise ValueError("paint needs a color")
        cx0, cy0, cx1, cy1 = x0, y0, x1, y1
        rgb = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
        result = np.empty((cy1 - cy0, cx1 - cx0, 3), np.uint8)
        result[:] = rgb
    else:
        margin = int(max(x1 - x0, y1 - y0) * CONTEXT) + 8
        cx0, cy0 = max(0, x0 - margin), max(0, y0 - margin)
        cx1, cy1 = min(layout.width, x1 + margin), min(layout.height, y1 + margin)
        result = None
    mask = stroke_mask(strokes, cx0, cy0, cx1 - cx0, cy1 - cy0)
    if not mask.any():
        return []
    if mode == "smart":
        # The letters found in the painted area of the original (the clean image may already be
        # half erased there), repaired on the clean image with LaMa and a Poisson colour match.

        # Everything starts from the ORIGINAL: the automatic erase may already have smeared the
        # whole box (作品W2 1화 #7), and repairing on top of the smear only smeared it again.
        # In the painted area the artwork comes back as it was; only the letters are repaired,
        # with the original picture around them as context.
        original = SliceCanvas(layout).crop(cy0, cy1, cx0, cx1)
        result, mask, _letters = smart_erase(original, mask, lama_factory(), translucent)
    elif result is None:
        crop = canvas.crop(cy0, cy1, cx0, cx1)
        result = lama_factory().inpaint(crop, mask)
    touched = canvas.touched(cy0, cy1)
    backup(folder, [clean_path(folder, layout.slices[i].file) for i in touched])
    canvas.paste(cy0, cx0, result, mask)
    canvas.save_slices(touched)
    return touched


#: Letters' mask grown by this share of the box's long side (at least TEXT_GROW_MIN px) before the
#: rest of the box is restored: their glow and anti-aliased edge stay erased.
TEXT_GROW = 0.05
TEXT_GROW_MIN = 6
TEXT_GROW_MAX = 14  # a glow is never wider; 5% of a 1200 px box (60 px) covered the whole sea
#: Context around a box for the masks (the segmentation model reads a little surrounding).
TEXT_CONTEXT = 0.25


INK_KERNEL = 25  # px: strokes thinner than this stand out of a closing (black-hat / top-hat)
INK_DIFF = 30  # grey levels a stroke must stand out by
INK_DIFF_TEXTURE = 80  # ... where the background is textured
INK_MIN_AREA = 100  # px: smaller bits are texture
SMOOTH_MAD = 4  # local median absolute deviation (grey levels): below it, a smooth background
SMOOTH_WINDOW = 31
NEAR = 8  # px: strokes this close to smooth background count as over it
RING = 10  # px around a stroke where its background is judged
SMOOTH_SHARE = 0.3  # a stroke counts as lettering when this share of the background around it is smooth


def ink_strokes(original: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """Thin dark (or light) strokes drawn over a smooth background in `box`: hand lettering the
    segmentation model misses when a big box is shrunk to its input (作品W2 1화 #11, grey
    strokes over a sky and a sea). A stroke is kept whole when most of it lies on smooth
    background, so a letter's tail crossing textured artwork stays lettering; bits of texture
    (waves, a ship's rigging) do not."""

    x0, y0, x1, y1 = box
    grey = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (INK_KERNEL, INK_KERNEL))
    out = np.zeros(grey.shape, bool)
    dark = cv2.morphologyEx(grey, cv2.MORPH_BLACKHAT, kernel)
    light = cv2.morphologyEx(grey, cv2.MORPH_TOPHAT, kernel)
    # The texture of the picture around the strokes, robust to the strokes themselves: the local
    # median deviation from the local median (thin letters and their outlines are a minority of
    # any window, the waves of a sea are not). Means over a closing or over masked pixels let the
    # sea read as smooth (#11).
    median = cv2.medianBlur(grey, SMOOTH_WINDOW)
    spread = cv2.medianBlur(cv2.absdiff(grey, median), SMOOTH_WINDOW)
    smooth = spread < SMOOTH_MAD
    # Judged next to the strokes, not on them (a thick stroke fills its own window): a stroke
    # touching smooth background is over smooth background.
    near_smooth = cv2.dilate(smooth.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=NEAR) > 0
    inside = np.zeros(grey.shape, bool)
    inside[y0:y1, x0:x1] = True
    for strength in (dark, light):
        # Over texture only strong strokes: a letter's black tail crossing the sea, not the waves
        # it touches (they joined it into one component that swallowed the sea band, #11).
        strokes = np.where(near_smooth, strength > INK_DIFF, strength > INK_DIFF_TEXTURE)
        count, labels, stats, _ = cv2.connectedComponentsWithStats((strokes & inside).astype(np.uint8))
        for i in range(1, count):
            if stats[i, cv2.CC_STAT_AREA] < INK_MIN_AREA:
                continue
            part = labels == i
            grown = cv2.dilate(part.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=RING) > 0
            ring = grown & ~part & ~(strength > INK_DIFF)
            if ring.any() and smooth[ring].mean() >= SMOOTH_SHARE:
                out |= part
    return out


def text_mask(original: np.ndarray, box: tuple[int, int, int, int], segmenter=None) -> np.ndarray | None:
    """Where the letters are in `box` of an original crop, grown over their glow: the hand-made
    lettering mask, every off-colour pixel on a plain background, and thin strokes over smooth
    background. None when nothing is found (restoring the box would bring the text back).

    `segmenter` is not used here: on a big box it marked a ship as text and missed the letters
    (it shrinks the box to 384 px), so the ship stayed smeared (作品W2 1화 #11, 2026-11-09)."""

    from kutoon_engine.inpaint.masks import UNIFORM_STD, glyph_mask, lettering_mask_info

    x0, y0, x1, y1 = box
    hand, _mode = lettering_mask_info(original, box)
    found = np.zeros(original.shape[:2], bool)
    if hand is not None:
        found |= hand > 0
    # On a plain background, everything off its colour is lettering (plain type the lettering mask,
    # made for outlined and glowing letters, may not see). Not on artwork: it would be all of it.
    glyphs, _background, spread = glyph_mask(original, box)
    if spread <= UNIFORM_STD:
        found |= glyphs > 0
    found |= ink_strokes(original, box)
    inside = np.zeros_like(found)
    inside[y0:y1, x0:x1] = True
    found &= inside
    # A hand-made mask that fell back to (nearly) the whole box would restore nothing: ignored.
    if hand is not None and (hand[y0:y1, x0:x1] > 0).mean() > 0.9:
        found = (ink_strokes(original, box) | ((glyphs > 0) if spread <= UNIFORM_STD else False)) & inside
    if not found.any():
        return None
    grow = min(TEXT_GROW_MAX, max(TEXT_GROW_MIN, round(max(x1 - x0, y1 - y0) * TEXT_GROW)))
    return cv2.dilate(found.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=grow) > 0


def restore_around_text(
    layout: StripLayout, folder: Path, boxes: list[tuple[float, float, float, float]], segmenter=None
) -> list[int]:
    """Puts the original back in each box except where its letters are: the erase keeps the text
    gone while artwork it repainted around the letters returns (one click instead of brushing
    "restore" around every letter). Returns the slices rewritten; undoable like a brush touch-up."""
    canvas = CleanCanvas(layout, folder)
    original = SliceCanvas(layout)
    patches = []
    for box in boxes:
        x0, y0, x1, y1 = (round(v) for v in box)
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(layout.width, x1), min(layout.height, y1)
        if x1 - x0 < 4 or y1 - y0 < 4:
            continue
        m = int(max(x1 - x0, y1 - y0) * TEXT_CONTEXT) + 8
        cx0, cy0 = max(0, x0 - m), max(0, y0 - m)
        cx1, cy1 = min(layout.width, x1 + m), min(layout.height, y1 + m)
        crop = original.crop(cy0, cy1, cx0, cx1)
        local = (x0 - cx0, y0 - cy0, x1 - cx0, y1 - cy0)
        letters = text_mask(crop, local, segmenter)
        if letters is None:
            continue
        keep = np.zeros(crop.shape[:2], bool)
        keep[local[1] : local[3], local[0] : local[2]] = True
        keep &= ~letters
        if keep.any():
            patches.append((cy0, cx0, crop, (keep * 255).astype(np.uint8)))
    if not patches:
        return []
    touched = sorted({i for cy0, _, crop, _ in patches for i in canvas.touched(cy0, cy0 + crop.shape[0])})
    backup(folder, [clean_path(folder, layout.slices[i].file) for i in touched])
    for cy0, cx0, crop, mask in patches:
        canvas.paste(cy0, cx0, crop, mask)
    canvas.save_slices(touched)
    return touched


#: 智能去字: a person paints roughly over the letters; the letters found inside are erased.
SMART_KERNEL = 61  # px: strokes thinner than this stand out of a closing / opening
SMART_CORE = 45  # grey levels: a stroke's core stands out by this much
SMART_SOFT = 12  # ... and its soft (motion-blurred, anti-aliased) edge by this much
SMART_MIN_AREA = 60  # px: smaller bits are speckle
SMART_REACH = 30  # px a stroke touched by the paint may run beyond it (one rough stroke rarely covers a letter)
SMART_GROW = 3  # px added around the result: the last grey of an edge
SMART_EDGE = 14  # px a stroke's soft edge may extend from its core
FEATHER_SIGMA = 2.5
PLAIN_LIGHT = 225  # median grey above which the background is plain and light
SMART_SHARE = 0.25  # share of a stroke the paint must cover for the stroke to count as lettering


class SmartUnclear(ValueError):
    """智能去字 could not tell the letters from the artwork in the painted area."""


def smart_mask(original: np.ndarray, painted: np.ndarray) -> np.ndarray:
    """The letters inside a rough painted area of an original crop: dark or light strokes that
    stand out of the picture (a closing / opening removes them), each kept whole when the paint
    touches it (within SMART_REACH of the paint), grown over its soft edge. When nothing letter-
    like is found the painted area itself is returned (a style these tests do not catch)."""

    painted = painted > 0
    grey = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (SMART_KERNEL, SMART_KERNEL))
    reach = cv2.dilate(painted.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=SMART_REACH) > 0
    found = np.zeros(painted.shape, bool)
    for strength in (
        cv2.morphologyEx(grey, cv2.MORPH_BLACKHAT, kernel),  # dark letters
        cv2.morphologyEx(grey, cv2.MORPH_TOPHAT, kernel),  # light letters
    ):
        core = ((strength > SMART_CORE) & reach).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(core)
        keep = np.zeros(painted.shape, np.uint8)
        for i in range(1, count):
            part = labels == i
            # Mostly under the paint: a letter the paint ran along. A bird the brush only grazed
            # stays (16.webp).
            if stats[i, cv2.CC_STAT_AREA] >= SMART_MIN_AREA and float(painted[part].mean()) >= SMART_SHARE:
                keep[part] = 1
        # Grown over the soft edge while it still stands out, never beyond the reach.
        soft = ((strength > SMART_SOFT) & reach).astype(np.uint8)
        for _ in range(SMART_EDGE):  # a motion-blurred edge is this wide; further is something else (a bird)
            grown = cv2.dilate(keep, np.ones((3, 3), np.uint8)) & soft
            if (grown == keep).all():
                break
            keep = grown
        found |= keep > 0
    if not found.any():
        return painted
    return cv2.dilate(found.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=SMART_GROW) > 0


def smart_erase(
    original: np.ndarray, paint: np.ndarray, lama, translucent: bool | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(result, mask to paste, letters found) for 智能去字 on an original crop. Each separate patch of paint is
    judged on its own: translucent letters (grey face, dark outline) are unblended, solid ones
    found and repaired. Everything starts from the original: in the painted area the artwork
    comes back as it was and only the letters are repaired.

    (A refusal when most of the paint read as letters was removed: a person painting tightly
    along the letters makes exactly that, 作品W2 1화 #7, 2026-11-09.)"""

    from kutoon_engine.inpaint.blend import harmonize
    from kutoon_engine.inpaint.translucent import looks_translucent, separate

    paint = paint > 0
    base = original.copy()
    repair = np.zeros(paint.shape, bool)
    letters = np.zeros(paint.shape, bool)
    count, labels = cv2.connectedComponents(paint.astype(np.uint8))
    for i in range(1, count):
        part = labels == i
        if translucent if translucent is not None else looks_translucent(original, part):
            sep = separate(original, part)
            base = np.where((sep.letters & ~sep.repair)[..., None], sep.unblended, base)
            repair |= sep.repair
            letters |= sep.letters
            # Where the same letters cross a plain light background (white above the panel),
            # their face matches it and only the outline shows: erased as solid letters.
            grey = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY)
            plain = cv2.medianBlur(grey, 31) > PLAIN_LIGHT
            solid = smart_mask(original, part & plain) & cv2.dilate(
                plain.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=6
            ).astype(bool)
            repair |= solid
            letters |= solid
        else:
            found = smart_mask(original, part)
            repair |= found
            letters |= found
    hole = (repair * 255).astype(np.uint8)
    if repair.any():
        painted = lama.predict(base, hole) if hasattr(lama, "predict") else lama.inpaint(base, hole)
        base = harmonize(base, painted, repair)
    # Feathered edges: the changed pixels blend into the original over a few px, so the edges of
    # the unblended face and of the repairs do not show as steps (作品W2 1화 #7, 2026-11-09).
    changed = letters | repair
    alpha = cv2.GaussianBlur(changed.astype(np.float32), (0, 0), FEATHER_SIGMA)
    alpha = np.maximum(
        alpha, cv2.erode(changed.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2).astype(np.float32)
    )
    alpha = np.clip(alpha * 1.5, 0, 1)[..., None]
    base = np.clip(np.rint(original.astype(np.float32) * (1 - alpha) + base.astype(np.float32) * alpha), 0, 255).astype(
        np.uint8
    )
    # In the painted area outside the letters: the original as it was.
    reach = cv2.dilate(changed.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=int(3 * FEATHER_SIGMA)) > 0
    mask = ((paint | reach) * 255).astype(np.uint8)
    return base, mask, letters | repair


# -- 智能去字 with Nano Banana ---------------------------------------------------------------

NANO_GROUP = 120  # px: paint closer than this goes in one call, farther apart in separate ones
NANO_TAKE = 6  # px the taken area grows past the paint (the letters' soft edge)
NANO_FOREIGN = NANO_TAKE  # px around the paint the checks look at: what is taken from the answer.
# Rough paint leaves half a letter outside it; beyond the taken area nothing changes, so a letter
# left there is the paint's extent, not a failed erase (쾅탕탕탕 painted roughly, 2026-11-11).
NANO_WHITENED = 0.05  # share of the painted picture turned pure white: a wrong fill
NANO_PLAIN = 10.0  # grey-level std of the picture around the paint: below, a plain place (a bubble)


class NanoRejected(RuntimeError):
    """Nano Banana's answers did not pass the checks: nothing was changed."""


def _paint_groups(paint: np.ndarray) -> list[np.ndarray]:
    """The painted pixels split into groups far enough apart to be sent separately."""
    near = cv2.dilate(paint.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=NANO_GROUP // 2)
    count, labels = cv2.connectedComponents(near)
    return [(labels == i) & (paint > 0) for i in range(1, count)]


def nano_problem(before: np.ndarray, after: np.ndarray, paint: np.ndarray, probability) -> str | None:
    """Why a redraw of the painted letters cannot be used (letters left, or new ones written), or
    None. Only the painted area counts (other text nearby is left alone). New letters are looked
    for when the place is plain (an emptied bubble, a flat sky): on textured art the segmentation
    model reads railings and spray as letters after any redraw."""
    from kutoon_engine.inpaint.clean import SFX_STROKES_GONE, SFX_TEXT_TRUSTED
    from kutoon_engine.inpaint.verify import FOUND_LEFT, GHOST_MIN, GHOST_SHARE, inspect

    if probability is None:
        return None
    ys, xs = np.nonzero(paint)
    box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    near = cv2.dilate(paint.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=NANO_FOREIGN) > 0

    # Only what the segmentation model reads near the paint counts (other text nearby is not this
    # erase's). Masking its reading, not the picture: a flat fill outside the paint made an edge it
    # read as letters, the same before and after (씨익, 4화: a perfect erase rejected, 2026-11-11).
    def nearby(image: np.ndarray) -> np.ndarray:
        return probability(image) * near

    ring = (cv2.dilate(near.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=12) > 0) & ~near
    plain = ring.any() and float(cv2.cvtColor(before, cv2.COLOR_RGB2GRAY)[ring].std()) < NANO_PLAIN
    # Where the letters are, for when the segmentation model does not see them (thin pen strokes):
    # the strokes found in the paint, not the whole paint (shirt folds under it are no ghost).
    strokes = smart_mask(before, paint.astype(np.uint8)) > 0
    hint = (strokes & paint) if (strokes & paint).sum() >= 20 else paint
    v = inspect(before, after, box, nearby, None, hint.astype(np.uint8), plain_only=not plain)
    left = v.text_left
    if (
        left
        and v.text <= SFX_TEXT_TRUSTED
        and v.found <= FOUND_LEFT
        and not (v.ghost_before > GHOST_MIN and v.ghost > GHOST_SHARE * v.ghost_before)
        and v.same < SFX_STROKES_GONE
    ):
        left = False  # thin strokes the model hardly sees, gone from the picture: texture read as text
    if left:
        return "字没去干净"
    # White patches where the picture was neither white nor lettering (a paper fill gone wrong,
    # 씨익 2026-11-11): never written to the page.
    g_before = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY)
    picture = paint & (before.min(axis=2) < 235) & (g_before >= 80)
    whitened = picture & (after.min(axis=2) >= 250)
    if picture.sum() >= 200 and whitened.sum() > NANO_WHITENED * picture.sum():
        return "补出了白块"
    if plain and v.text_added:
        return "画出了新的文字"
    return None


def _nano_smart(layout, folder, canvas, strokes, nano, probability) -> list[int]:
    from kutoon_engine.inpaint.nano import nano_erase, window
    from kutoon_engine.llm.gemini import BRUSH_ERASE_PROMPT, RETRY_NO_TEXT

    x0, y0, x1, y1 = bounds(strokes, layout)
    paint = stroke_mask(strokes, x0, y0, x1 - x0, y1 - y0) > 0
    original = SliceCanvas(layout)
    results = []
    for n, group in enumerate(_paint_groups(paint), 1):
        ys, xs = np.nonzero(group)
        gx0, gy0, gx1, gy1 = x0 + int(xs.min()), y0 + int(ys.min()), x0 + int(xs.max()) + 1, y0 + int(ys.max()) + 1
        wx0, wy0, wx1, wy1 = window((layout.height, layout.width), (gx0, gy0, gx1, gy1))
        crop = original.crop(wy0, wy1, wx0, wx1)  # from the original: the clean image may be smeared
        local = np.zeros(crop.shape[:2], bool)
        sy0, sx0 = y0 - wy0, x0 - wx0
        local[sy0 : sy0 + group.shape[0], sx0 : sx0 + group.shape[1]] = group
        take = cv2.dilate(local.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=NANO_TAKE)
        problem = None
        for prompt in (BRUSH_ERASE_PROMPT, f"{BRUSH_ERASE_PROMPT} {RETRY_NO_TEXT}"):
            patched, taken = nano_erase(
                crop, (gx0 - wx0, gy0 - wy0, gx1 - wx0, gy1 - wy0), nano, prompt, take, changed_only=True
            )
            problem = nano_problem(crop, patched, local, probability)
            if problem is None:
                results.append((wy0, wx0, patched, taken))
                break
        if problem is not None:
            where = f"第 {n} 处涂抹" if len(results) or n > 1 else "涂抹处"
            raise NanoRejected(
                f"Nano Banana 两次结果都未通过检查（{where}{problem}），图片没有修改。可以调整涂抹范围再试。"
            )
    touched = sorted({i for wy0, _wx0, patched, _t in results for i in canvas.touched(wy0, wy0 + patched.shape[0])})
    backup(folder, [clean_path(folder, layout.slices[i].file) for i in touched])
    for wy0, wx0, patched, taken in results:
        canvas.paste(wy0, wx0, patched, taken)
    canvas.save_slices(touched)
    return touched
