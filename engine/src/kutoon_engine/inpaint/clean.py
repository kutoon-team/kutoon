"""Produce one clean image per slice: source text erased where a translation will go."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from kutoon_engine.inpaint.generative import GenerativeEraser
from kutoon_engine.inpaint.lama import LamaInpainter
from kutoon_engine.inpaint.masks import (
    GLOW_LIMIT,
    SURFACE_RING,
    UNIFORM_STD,
    art_from_outside,
    box_mask,
    glow_left,
    glyph_mask,
    grow_halo,
    leftover,
    leftover_ghost,
    leftover_ink,
    lettering_mask_info,
    paper_spread,
    surface_fill,
    within_background,
)
from kutoon_engine.inpaint.segment import TextSegmenter, choose
from kutoon_engine.inpaint.verify import FOUND_LEFT, GHOST_MIN, GHOST_SHARE, TEXT_LEFT, Verdict, inspect
from kutoon_engine.schemas import RegionKind, ReviewRegion, StripLayout
from kutoon_engine.translate.polish import is_sfx

log = logging.getLogger(__name__)

CLEAN_DIR = "clean"
CONTEXT = 0.6  # crop margin around a region, as a fraction of its long side (LaMa needs surroundings)
BUBBLE_INSET = 0.12
FLAT_PAPER = 2.0
#: px kept between the fill and artwork reaching into a bubble's box: its ring then lies on paper.
ART_CLEARANCE = SURFACE_RING + 3  # spread of a bubble's paper below which it is flat (white bubbles of E06: ~0)
LEFTOVER_LIMIT = 0.01  # share of lettering allowed to survive a lettering-shaped erase
FILL_LEFTOVER_LIMIT = 0.05
FILL_GHOST_LIMIT = 0.2  # a pale ghost of the letters (第1话 of 作品W4: #25 0.61, kept #15 0.06)


def needs_clean(region: ReviewRegion) -> bool:
    """Where text was read or will be typeset, and every sound effect: one left untranslated
    (unreadable lettering, 1화 #115) is still lettering to remove. 去字 comes right after 识别
    (user's order, 2026-12-23), before any translation: what OCR read is what gets erased."""
    # Gemini having looked at it and seen artwork, not lettering (sfx_translator set, no
    # translation): left alone.
    return bool((region.translation or region.draft_text or region.source_text or "").strip()) or (
        is_sfx(region) and not region.sfx_translator
    )


def residue(before, after, mask, box, mode: str) -> bool:
    """Lettering survived the erase. White specks only mean something for white-outlined
    lettering; with a light background (fill mode) only the lettering's colour is checked,
    a little more loosely, as same-coloured artwork (flower outlines) stays on purpose."""
    if mode == "fill":
        return (
            leftover_ink(before, after, box) > FILL_LEFTOVER_LIMIT
            or leftover_ghost(before, after, box) > FILL_GHOST_LIMIT
        )
    return leftover(before, after, mask, box) > LEFTOVER_LIMIT


def _text_area(region: ReviewRegion) -> tuple[float, float, float, float] | None:
    if region.text_box is not None:
        return tuple(region.text_box)  # type: ignore[return-value]
    if region.bubble_box is not None:
        x0, y0, x1, y1 = region.bubble_box
        dx, dy = (x1 - x0) * BUBBLE_INSET, (y1 - y0) * BUBBLE_INSET
        return (x0 + dx, y0 + dy, x1 - dx, y1 - dy)
    return None


class SliceCanvas:
    """Native-resolution slice images, loaded on demand and written back once at the end."""

    def __init__(self, layout: StripLayout) -> None:
        self.layout = layout
        self.root = Path(layout.root)
        self.images: dict[int, np.ndarray] = {}

    def slice_array(self, index: int) -> np.ndarray:
        if index not in self.images:
            s = self.layout.slices[index]
            with Image.open(self.root / s.file) as im:
                self.images[index] = np.asarray(ImageOps.exif_transpose(im).convert("RGB")).copy()
        return self.images[index]

    def crop(self, y0: int, y1: int, x0: int, x1: int) -> np.ndarray:
        """Strip-space crop assembled from the (possibly already cleaned) slices, at strip width."""
        out = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
        for index, s in enumerate(self.layout.slices):
            top, bottom = max(y0, s.offset_y), min(y1, s.offset_y + s.strip_height)
            if bottom <= top:
                continue
            native = self.slice_array(index)
            if s.scale != 1:
                native = np.asarray(Image.fromarray(native).resize((self.layout.width, s.strip_height)))
            out[top - y0 : bottom - y0] = native[top - s.offset_y : bottom - s.offset_y, x0:x1]
        return out

    def paste(self, y0: int, x0: int, patch: np.ndarray, mask: np.ndarray) -> None:
        """Write the masked pixels of a strip-space patch back into the slices they belong to."""
        h, w = patch.shape[:2]
        for index, s in enumerate(self.layout.slices):
            top, bottom = max(y0, s.offset_y), min(y0 + h, s.offset_y + s.strip_height)
            if bottom <= top:
                continue
            native = self.slice_array(index)
            part, part_mask = patch[top - y0 : bottom - y0], mask[top - y0 : bottom - y0]
            ny0 = round((top - s.offset_y) / s.scale)
            nx0 = round(x0 / s.scale)
            if s.scale != 1:
                size = (max(1, round(w / s.scale)), max(1, round((bottom - top) / s.scale)))
                part = np.asarray(Image.fromarray(part).resize(size))
                part_mask = np.asarray(Image.fromarray(part_mask).resize(size, Image.Resampling.NEAREST))
            ph, pw = part.shape[:2]
            ph, pw = min(ph, native.shape[0] - ny0), min(pw, native.shape[1] - nx0)
            region = native[ny0 : ny0 + ph, nx0 : nx0 + pw]
            sel = part_mask[:ph, :pw] > 0
            region[sel] = part[:ph, :pw][sel]

    def save(self, folder: Path) -> list[Path]:
        folder.mkdir(parents=True, exist_ok=True)
        written = []
        for index, s in enumerate(self.layout.slices):
            target = folder / (Path(s.file).stem + ".png")
            image = self.images.get(index)
            if image is None:  # untouched slice: still provide a clean copy so the set is complete
                image = self.slice_array(index)
            Image.fromarray(image).save(target, optimize=False, compress_level=3)
            written.append(target)
        return written


@dataclass
class CleanReport:
    solid: int = 0
    inpainted: int = 0  # LaMa or generative
    generated: int = 0  # of which redrawn by the generative model
    escalated: int = 0  # regions where the first method tried failed the checks
    flagged: list[str] = field(default_factory=list)  # regions no method erased cleanly


#: Context the generative model sees around a region (its window is cut from this crop).
GENERATIVE_MARGIN = 320


def _text_mask(
    crop: np.ndarray, local, segmenter: TextSegmenter | None, hand: tuple[np.ndarray | None, str]
) -> tuple[np.ndarray | None, str]:
    """The letters' strokes: the segmentation model's when it is trustworthy (`segment.choose`),
    else the hand-made mask. Only used to judge redraws: as an erase mask the model's tight strokes
    leave ghosts of the letters' soft edges behind (LaMa, 1_1화 #100/#102/#9, 2026-11-06)."""
    mask, mode = hand
    if segmenter is None:
        return mask, mode
    try:
        model = segmenter.mask(crop, local)
    except Exception:
        log.exception("text segmentation failed; hand-made mask")
        return mask, mode
    return choose(crop.shape[:2], local, mask, mode, model)


@dataclass
class StripMask:
    """A mask cut from the strip: `mask` covers the area starting at `origin` (x, y)."""

    origin: tuple[int, int]
    mask: np.ndarray

    def crop(self, x0: int, y0: int, shape: tuple[int, int]) -> np.ndarray:
        """This mask over another crop of the strip starting at (x0, y0) with `shape` (h, w)."""
        out = np.zeros(shape, np.uint8)
        ox, oy = self.origin
        h, w = self.mask.shape
        sx0, sy0 = max(x0, ox), max(y0, oy)
        sx1, sy1 = min(x0 + shape[1], ox + w), min(y0 + shape[0], oy + h)
        if sx1 > sx0 and sy1 > sy0:
            out[sy0 - y0 : sy1 - y0, sx0 - x0 : sx1 - x0] = self.mask[sy0 - oy : sy1 - oy, sx0 - ox : sx1 - ox]
        return out


def _generative(
    canvas: SliceCanvas,
    eraser: GenerativeEraser,
    width: int,
    height: int,
    box,
    segmenter: TextSegmenter | None = None,
    container: bool = False,
) -> Generated | None:
    """Redraw the lettering in `box` with the generative model, on a crop with enough context.
    Nothing is written: the caller checks the result first. A rejected redraw may still give a
    `hint` of where the letters are, for LaMa (on its own, smaller crop: a larger one costs LaMa
    resolution, ghosts of the letters)."""
    x0, y0, x1, y1 = box
    margin = max(int(max(x1 - x0, y1 - y0) * CONTEXT) + 8, GENERATIVE_MARGIN)
    cx0, cy0 = max(0, x0 - margin), max(0, y0 - margin)
    cx1, cy1 = min(width, x1 + margin), min(height, y1 + margin)
    crop = canvas.crop(cy0, cy1, cx0, cx1)
    local = (x0 - cx0, y0 - cy0, x1 - cx0, y1 - cy0)
    mask, mode = lettering_mask_info(crop, local)
    hole = mask if mask is not None else box_mask(crop.shape[:2], local)
    # The segmentation model's strokes (when trustworthy) tell whether the redraw really removed
    # the letters; the hand-made mask over-reaches and its untouched background read as "kept".
    letters, by = _text_mask(crop, local, segmenter, (mask, mode))
    try:
        # The eraser judges its own result: the colour-based residue check misreads art that
        # shares the letters' hue as leftover letters.
        erased = eraser.erase(crop, hole, local, letters if by == "seg" else None, container=container)
    except Exception:
        log.exception("generative erase failed; using LaMa")
        return None
    image = None
    if erased.image is not None and erased.touched is not None:
        image = StripPatch((cx0, cy0), erased.image, erased.touched)
    return Generated(image=image, hint=None if erased.hint is None else StripMask((cx0, cy0), erased.hint))


@dataclass
class StripPatch:
    """An erased crop of the strip starting at `origin` (x, y); `mask`: the pixels to write."""

    origin: tuple[int, int]
    image: np.ndarray
    mask: np.ndarray

    def view(self, x0: int, y0: int, base: np.ndarray) -> np.ndarray:
        """`base` (a crop of the strip at (x0, y0)) with this patch's pixels written over it."""
        out = base.copy()
        h, w = base.shape[:2]
        ox, oy = self.origin
        ph, pw = self.mask.shape
        sx0, sy0 = max(x0, ox), max(y0, oy)
        sx1, sy1 = min(x0 + w, ox + pw), min(y0 + h, oy + ph)
        if sx1 > sx0 and sy1 > sy0:
            sel = self.mask[sy0 - oy : sy1 - oy, sx0 - ox : sx1 - ox] > 0
            part = out[sy0 - y0 : sy1 - y0, sx0 - x0 : sx1 - x0]
            part[sel] = self.image[sy0 - oy : sy1 - oy, sx0 - ox : sx1 - ox][sel]
        return out


@dataclass
class Generated:
    """`image`: the redraw, when the eraser kept it; `hint`: where the model found the letters."""

    image: StripPatch | None
    hint: StripMask | None


#: `Verdict.same` above which a generative result flagged as a blob is the letters left in place.
GENERATIVE_SAME = 0.85
SFX_TEXT_TRUSTED = 0.6  # above this the segmentation model really sees letters left
SFX_STROKES_GONE = 0.5  # fine-detail correlation of the strokes before/after: below, they are gone


@dataclass
class Attempt:
    """One way of erasing a region, with the checks' verdict on it."""

    method: str  # "fill" | "lama" | "generative" | "nano"
    patch: StripPatch
    verdict: Verdict | None = None

    def passed(self) -> bool:
        if self.verdict is None:  # nothing to check with: trusted as before the checks existed
            return True
        if self.method == "nano":
            # The image model recolours freely (no blob check); it must neither leave the letters
            # nor write new ones (it letters bubbles it emptied).
            return not self.verdict.text_left and not self.verdict.text_added
        if self.method == "generative":
            # The eraser already rejects invented colours itself; the colour checks here misread a
            # plausible redraw (dark hair where white letters were) as a blob. A blob whose strokes
            # are still where the letters were is the letters recoloured, not erased (orange outlined
            # SFX the segmentation model cannot see, 1화 #3; 0.93 there, at most 0.81 elsewhere).
            v = self.verdict
            return not v.text_left and not (v.blob and v.same > GENERATIVE_SAME)
        return not self.verdict.problems()

    def rank(self) -> tuple:
        """Sort key among failed attempts: letters left is worst, then a blob, then its size."""
        v = self.verdict
        if v is None:
            return (0, 0, 0.0)
        return (int(v.text_left), int(v.blob), v.stain)


def _order(fill_first: bool, plain_bubble: bool, generative: bool) -> list[str]:
    """Methods to try, cheapest that usually works first. A plain bubble goes to LaMa before the
    generative model (it rarely needs more); text over art and textured bubbles to the generative
    model first (LaMa smears texture)."""
    order = ["fill"] if fill_first else []
    if not generative:
        return [*order, "lama"]
    return [*order, *(["lama", "generative"] if plain_bubble else ["generative", "lama"])]


class _Tools:
    """Models shared by every region of a chapter, loaded on first use."""

    def __init__(self, lama_factory, eraser_factory, segmenter_factory) -> None:
        self._lama_factory = lama_factory
        self._eraser_factory = eraser_factory
        self._eraser_tried = False
        self._lama: LamaInpainter | None = None
        self._eraser: GenerativeEraser | None = None
        self.segmenter: TextSegmenter | None = None
        if segmenter_factory is not None:
            try:
                self.segmenter = segmenter_factory()
            except Exception:  # model missing or torch unavailable: hand-made masks as before
                log.exception("text segmenter unavailable")
        self.probability = getattr(self.segmenter, "probability", None)

    @property
    def lama(self) -> LamaInpainter:
        if self._lama is None:
            self._lama = self._lama_factory()
        return self._lama

    def eraser(self) -> GenerativeEraser | None:
        if self._eraser_factory is not None and not self._eraser_tried:
            self._eraser_tried = True
            try:
                self._eraser = self._eraser_factory()
            except Exception:  # model missing or failing to load: LaMa as before
                log.exception("generative eraser unavailable")
        return self._eraser


class _RegionErase:
    """The ways of erasing one region, each checked (`inpaint.verify`) on the region's crop."""

    def __init__(self, canvas: SliceCanvas, tools: _Tools, region: ReviewRegion, box, keep_out=(), rows=None) -> None:
        self.canvas, self.tools = canvas, tools
        layout = canvas.layout
        self.box = box
        x0, y0, x1, y1 = box
        margin = int(max(x1 - x0, y1 - y0) * CONTEXT) + 8
        top, bottom = rows if rows is not None else (0, layout.height)  # one panel: its own picture only
        self.cx0, self.cy0 = max(0, x0 - margin), max(top, y0 - margin)
        cx1, cy1 = min(layout.width, x1 + margin), min(bottom, y1 + margin)
        self.crop = canvas.crop(self.cy0, cy1, self.cx0, cx1)
        # Other regions' text inside this one's box (a bubble the SFX box was drawn over): not this
        # region's letters, so the checks do not see it ("text left" whenever a redraw kept it).
        self.foreign = np.zeros(self.crop.shape[:2], bool)
        for kx0, ky0, kx1, ky1 in keep_out:
            fx0, fy0 = max(0, int(kx0) - self.cx0), max(0, int(ky0) - self.cy0)
            fx1, fy1 = min(self.crop.shape[1], int(kx1) - self.cx0), min(self.crop.shape[0], int(ky1) - self.cy0)
            if fx1 > fx0 and fy1 > fy0:
                self.foreign[fy0:fy1, fx0:fx1] = True
        self.local = (x0 - self.cx0, y0 - self.cy0, x1 - self.cx0, y1 - self.cy0)
        if region.quad is not None:
            # Outside a turned box is not this region's: left out of the checks like other text.
            self.foreign |= ~_quad_mask(region.quad, self.cx0, self.cy0, self.crop.shape[:2])
        lx0, ly0, lx1, ly1 = self.local

        self.in_bubble = region.kind is RegionKind.BUBBLE and not is_sfx(region)
        self.sfx = is_sfx(region)
        self.glyphs, self.background, spread = glyph_mask(self.crop, self.local)
        self.uniform = spread <= UNIFORM_STD
        # A bubble on flat paper whose box edge also crosses the picture (open at a panel's top):
        # judged by the ring around its letters instead (surface_fill).
        patch = self.crop[ly0:ly1, lx0:lx1, :3]
        self.flat_paper = self.in_bubble and paper_spread(patch, self.background) <= FLAT_PAPER
        self.covered = float((self.glyphs[ly0:ly1, lx0:lx1] > 0).mean())
        # Only the lettering (outline + strokes) is handed to LaMa, so the artwork around it is not
        # repainted. Dialogue keeps its glyph mask: plain type, not hand lettering.
        self.letters, self.mode = (
            (self.glyphs, "fill") if self.in_bubble else lettering_mask_info(self.crop, self.local)
        )
        if region.quad is not None:
            # Only the letters inside the turned box are this region's to erase.
            inside = ~self.foreign
            self.glyphs = np.where(inside, self.glyphs, 0).astype(self.glyphs.dtype)
            if self.letters is not None:
                self.letters = np.where(inside, self.letters, 0).astype(self.letters.dtype)
        self.generated: Generated | None = None

    def order(self, generative: bool) -> list[str]:
        fillable = self._plain_fill() is not None
        # A flat bubble the fill could not take (letters against the picture) still goes to LaMa
        # first: on its paper LaMa paints paper, the generative model painted the picture over the
        # whole bubble (E06 #20).
        return _order(fillable, (fillable or self.flat_paper) and self.in_bubble, generative)

    def check(self, attempt: Attempt) -> Attempt:
        hint = self.letters if self.letters is not None else self.glyphs
        after = attempt.patch.view(self.cx0, self.cy0, self.crop)
        before = self.crop
        if self.foreign.any():  # the same plain colour in both: no text there, no change
            colour = np.median(before[self.foreign], axis=0).astype(before.dtype)
            before, after = before.copy(), after.copy()
            before[self.foreign] = colour
            after[self.foreign] = colour
            hint = np.where(self.foreign, 0, hint).astype(hint.dtype)
        plain_only = self.sfx or not self.in_bubble  # art around: new letters only on its plain parts
        attempt.verdict = inspect(before, after, self.local, self.tools.probability, None, hint, plain_only)
        v = attempt.verdict
        if (
            attempt.method in ("generative", "nano")
            and self.sfx
            and v.text > TEXT_LEFT
            and v.text <= SFX_TEXT_TRUSTED
            and v.found <= FOUND_LEFT
            and not (v.ghost_before > GHOST_MIN and v.ghost > GHOST_SHARE * v.ghost_before)
            and v.same < SFX_STROKES_GONE
        ):
            # Thin hand-drawn SFX strokes the segmentation model hardly sees: its "text left" is
            # then mostly spray and texture of the redrawn picture (촤아아 over sea spray, 1화:
            # 0.42 on a clean redraw), while the strokes themselves are gone (same 0.39; letters
            # really kept score 0.85+). Trusted as erased.
            log.info("region erase: SFX strokes gone (same %.2f), text %.2f read as texture", v.same, v.text)
            attempt.verdict = dataclasses.replace(v, text=TEXT_LEFT)
        return attempt

    def _plain_fill(self) -> tuple[np.ndarray, np.ndarray] | None:
        """(result, mask) of filling the letters from a smooth background fitted around them; None
        when the background is not that smooth. A diffusion fill (TELEA) used to step in for
        bubbles then and painted faceted blotches over a dark vignette (1화 #159, 2026-11-07)."""
        if not hasattr(self, "_fill"):
            self._fill = None
            # A bubble is judged by the ring around its letters (surface_fill): its box's own edge
            # may run into the picture (a bubble open at the top of a panel).
            if (self.uniform or self.flat_paper) and (self.in_bubble or self.covered < 0.6):
                halo = within_background(
                    self.crop, grow_halo(self.crop, self.glyphs, self.background), self.local, self.background
                )
                if self.in_bubble:
                    # Only the letters the bubble's paper surrounds: art reaching into the text box
                    # from outside the bubble is not lettering (it made the fill's edge "textured"
                    # and the bubble was repainted with the picture instead, E06 #20/#23).
                    art = art_from_outside(self.crop, self.background, ART_CLEARANCE)
                    halo = np.where(art, 0, halo).astype(halo.dtype)
                # Not over a fading glow around text on art (#23/#26): it would be filled into blotches.
                if self.in_bubble or glow_left(self.crop, halo) <= GLOW_LIMIT:
                    result = surface_fill(self.crop, halo)
                    if result is not None:
                        self._fill = (result, halo)
        return self._fill

    def fill(self) -> Attempt | None:
        """A plain bubble, or text on a truly smooth stretch of artwork: filled from the background."""
        plain = self._plain_fill()
        if plain is None:
            return None
        result, mask = plain
        return self.check(Attempt("fill", StripPatch((self.cx0, self.cy0), result, mask)))

    def generative(self) -> Attempt | None:
        eraser = self.tools.eraser()
        if eraser is None:
            return None
        layout = self.canvas.layout
        self.generated = _generative(
            self.canvas, eraser, layout.width, layout.height, self.box, self.tools.segmenter, self.in_bubble
        )
        if self.generated is None or self.generated.image is None:
            return None
        return self.check(Attempt("generative", self.generated.image))

    def lama(self) -> Attempt:
        lama = self.tools.lama
        crop, local = self.crop, self.local
        mask = self.letters
        if self.generated is not None and self.generated.hint is not None:
            # The model showed where the letters are (dark parts, glows the colour guess misses):
            # LaMa erases all of that.
            found = self.generated.hint.crop(self.cx0, self.cy0, crop.shape[:2])
            mask = found if mask is None else np.maximum(mask, found)
        if mask is None:
            mask = box_mask(crop.shape[:2], local)
            result = lama.inpaint(crop, mask)
        else:
            result = lama.inpaint(crop, mask)
            if residue(crop, result, mask, local, self.mode):
                # LaMa rebuilt part of the lettering: repaint the whole box (it then sees no text
                # at all) but only keep that repaint where the lettering was.
                result = lama.inpaint(crop, box_mask(crop.shape[:2], local))
        return self.check(Attempt("lama", StripPatch((self.cx0, self.cy0), result, mask)))


def _nano_attempt(job: _RegionErase, client, region: ReviewRegion, strict: bool = False) -> Attempt | None:
    """Nano Banana on a window around the region's box, checked on the region's crop; None when
    the call failed."""
    from kutoon_engine.inpaint.nano import nano_erase, window
    from kutoon_engine.llm.gemini import ERASE_PROMPT, RETRY_NO_TEXT, SFX_ERASE_PROMPT

    canvas = job.canvas
    layout = canvas.layout
    wx0, wy0, wx1, wy1 = window((layout.height, layout.width), job.box)
    crop = canvas.crop(wy0, wy1, wx0, wx1)
    x0, y0, x1, y1 = job.box
    prompt = SFX_ERASE_PROMPT if is_sfx(region) else ERASE_PROMPT  # an SFX: the bubbles left alone
    if strict:
        prompt = f"{prompt} {RETRY_NO_TEXT}"
    try:
        patched, taken = nano_erase(crop, (x0 - wx0, y0 - wy0, x1 - wx0, y1 - wy0), client, prompt)
    except Exception as exc:
        log.warning("Nano Banana failed for region %s (%s); usual erase instead", region.id, exc)
        return None
    return job.check(Attempt("nano", StripPatch((wx0, wy0), patched, taken)))


def _cascade(
    job: _RegionErase, eraser_factory, report: CleanReport, region: ReviewRegion, stop: Callable[[], None] | None = None
) -> Attempt:
    """The usual erase of one region (or one panel's part of it): the cheapest way that passes.
    `stop` raises when the user stopped the job: checked before each way (the generative redraw
    alone takes ~10 s)."""
    # The generative model is loaded on first use (a chapter of plain bubbles never needs it).
    generative = eraser_factory is not None
    methods = {"fill": job.fill, "generative": job.generative, "lama": job.lama}
    attempts: list[Attempt] = []
    chosen: Attempt | None = None
    for name in job.order(generative):
        if stop is not None:
            stop()
        attempt = methods[name]()
        if attempt is None:
            continue
        attempts.append(attempt)
        if attempt.passed():
            chosen = attempt
            break
    if chosen is None:
        chosen = min(attempts, key=Attempt.rank)
        report.flagged.append(region.id)
        log.info(
            "region %s: no erase passed the checks (%s); kept %s",
            region.id,
            ", ".join(f"{a.method}: {a.verdict.problems() if a.verdict else '?'}" for a in attempts),
            chosen.method,
        )
    if len(attempts) > 1:
        report.escalated += 1
    if chosen.method == "fill":
        report.solid += 1
    else:
        report.inpainted += 1
        report.generated += chosen.method == "generative"
    return chosen


PANEL_DARK = 80  # grey level of a panel border's line
PANEL_SPAN = 0.6  # share of the page width the line covers
PANEL_MAX = 12  # px: thicker is a dark area, not a border
PANEL_EDGE = 12  # px from the box's top and bottom: a border there is not crossed
PANEL_INSIDE = 0.85  # share of the box's width the line covers (under the letters too)


def _longest_run(row: np.ndarray) -> int:
    """Length of the longest run of True in a 1-D boolean array."""
    padded = np.concatenate(([False], row, [False])).astype(np.int8)
    edges = np.flatnonzero(np.diff(padded))
    return int((edges[1::2] - edges[::2]).max()) if edges.size else 0


def panel_borders(canvas: SliceCanvas, box) -> list[tuple[int, int]]:
    """Panel borders crossing `box`: bands of rows (start, end) where a dark straight line runs across
    most of the page *and* across the box.

    Counting dark pixels alone took the text rows of a white bubble on a black page for borders (the
    black around the bubble plus the letters passed 60%), and "redrawing" them striped the bubble
    black (第01话, 2026-12-19). A border is one unbroken line: the bubble interrupts the black, and
    inside the box a text row is mostly white.
    """
    x0, y0, x1, y1 = box
    if y1 - y0 < 4 * PANEL_EDGE:
        return []
    width = canvas.layout.width
    rows = canvas.crop(y0, y1, 0, width)
    dark_px = rows.max(axis=2) < PANEL_DARK
    inside = dark_px[:, max(0, int(x0)) : min(width, int(x1))]
    dark = np.array(
        [
            _longest_run(r) >= PANEL_SPAN * width and (inside[i].mean() if inside.shape[1] else 0) >= PANEL_INSIDE
            for i, r in enumerate(dark_px)
        ]
    )
    bands, start = [], None
    for i, d in enumerate(np.append(dark, False)):
        if d and start is None:
            start = i
        elif not d and start is not None:
            if i - start <= PANEL_MAX and start >= PANEL_EDGE and i <= (y1 - y0) - PANEL_EDGE:
                bands.append((y0 + start, y0 + i))
            start = None
    return bands


def redraw_borders(canvas: SliceCanvas, box, borders) -> None:
    """Each border line drawn back across the box, row by row from where the page shows it."""
    x0, _y0, x1, _y1 = box
    width = canvas.layout.width
    for b0, b1 in borders:
        a, b = max(0, b0 - 1), min(canvas.layout.height, b1 + 1)
        rows = canvas.crop(a, b, 0, width).copy()
        outside = np.ones(width, bool)
        outside[x0:x1] = False
        if not outside.any():
            continue
        for r in range(rows.shape[0]):
            colour = np.median(rows[r, outside], axis=0)
            rows[r, x0:x1] = colour
        mask = np.zeros(rows.shape[:2], np.uint8)
        mask[:, x0:x1] = 255
        canvas.paste(a, 0, rows, mask)


def _leftover_strokes(job: _RegionErase, chosen: Attempt) -> Attempt:
    """Coloured strokes the erase left (the redraw of a part painted a lone stroke back, 휙 8화):
    found by their colour on the result and repaired by LaMa, nothing else touched."""
    from kutoon_engine.inpaint.glow import coloured_letters, decolour_near

    view = chosen.patch.view(job.cx0, job.cy0, job.crop)
    left = coloured_letters(view, job.local)
    if left is None:
        return chosen
    # The whole stroke as the original drew it (with its halo), wherever some of it is left: the
    # redraw's blurred copy of it is wider than what still reads as coloured.
    drawn = coloured_letters(job.crop, job.local)
    if drawn is not None:
        _count, labels = cv2.connectedComponents((drawn > 0).astype(np.uint8))
        hit = np.unique(labels[(left > 0) & (labels > 0)])
        left = np.maximum(left, np.isin(labels, hit[hit > 0]).astype(np.uint8) * 255)
    fixed = decolour_near(job.tools.lama.inpaint(view, left), left)
    mask = np.maximum(_patch_mask(job, chosen), left)
    log.info("leftover coloured strokes repaired (%d px)", int((left > 0).sum()))
    return Attempt(chosen.method, StripPatch((job.cx0, job.cy0), fixed, mask), chosen.verdict)


def _patch_mask(job: _RegionErase, chosen: Attempt) -> np.ndarray:
    """`chosen`'s paste mask on the job's crop."""
    view = StripPatch(chosen.patch.origin, np.full(chosen.patch.image.shape, 255, np.uint8), chosen.patch.mask)
    return (view.view(job.cx0, job.cy0, np.zeros_like(job.crop)).max(axis=2) > 0).astype(np.uint8) * 255


FLAT_PULL = 10.0  # colour distance: a repair this far from a flat area's colour is left alone


def _flat_bands(original: np.ndarray, repaired: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """Flat-painted areas the hole cuts into (a dark band under neon letters, 불끈) filled with
    their own colour where the repair merely drifts from it: the hole's edge no longer shows as a
    wavy line across the flat colour. Lines and shading (larger differences) stay as repaired."""
    grey = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY).astype(np.float32)
    mean = cv2.blur(grey, (9, 9))
    flat = np.sqrt(np.maximum(cv2.blur(grey * grey, (9, 9)) - mean * mean, 0)) < 3.0
    flat &= ~hole
    ring = (cv2.dilate(hole.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=25) > 0) & ~hole
    count, labels = cv2.connectedComponents((flat & ring).astype(np.uint8))
    out = repaired.astype(np.float32)
    for i in range(1, count):
        part = labels == i
        if part.sum() < 200:
            continue
        colour = np.median(original[part].astype(np.float32), axis=0)
        # The hole's pixels that look like this area (close in colour) belong to it.
        near_part = cv2.dilate(part.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=40) > 0
        # Pulled toward its colour by how close the repair already is (no hard patch edges):
        # skin shading a few levels off barely moves, a band's wavy drift goes.
        dist = cv2.GaussianBlur(np.abs(out - colour).max(axis=2), (0, 0), 3)
        weight = np.clip(1 - dist / FLAT_PULL, 0, 1) * (hole & near_part)
        weight = cv2.GaussianBlur(weight.astype(np.float32), (0, 0), 3) * hole
        out = out * (1 - weight[..., None]) + colour * weight[..., None]
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def _glow_attempt(job: _RegionErase, tools: _Tools, region: ReviewRegion) -> Attempt | None:
    from kutoon_engine.inpaint.glow import NoGlow, glow_erase, neon_cores, neon_erase, neon_mask

    try:
        if neon_cores(job.crop, job.local) is not None:  # white cores in a coloured halo
            # The generative model redraws what the glow covered (cloth folds, skin) from exactly
            # the letters and their halo; LaMa and a membrane smeared both (불끈, 8화 2026-11-16).
            eraser = tools.eraser()
            if eraser is not None:
                hole = neon_mask(job.crop, job.local)
                try:
                    erased = eraser.erase(job.crop, hole, job.local, None)
                except Exception:
                    log.exception("generative erase of neon lettering failed; LaMa instead")
                    erased = None
                if erased is not None and erased.image is not None and erased.touched is not None:
                    # Only the letters and their halo are taken, the redraw's colour drift pulled
                    # back to the picture around them: pasting the redraw's whole rectangle showed
                    # as a lighter block, its outline as bulges on a dark edge (불끈).
                    from kutoon_engine.inpaint.blend import seamless

                    take = cv2.dilate((hole > 0).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0
                    fixed = seamless(job.crop, erased.image, take)
                    fixed = _flat_bands(job.crop, fixed, take)
                    return Attempt("generative", StripPatch((job.cx0, job.cy0), fixed, take.astype(np.uint8) * 255))
            result, mask = neon_erase(job.crop, job.local, tools.lama)
        else:
            result, mask = glow_erase(job.crop, job.local, tools.lama)
    except NoGlow:
        log.info("region %s: no glowing lettering found; usual erase", region.id)
        return None
    return Attempt("glow", StripPatch((job.cx0, job.cy0), result, mask))


def _why(attempt: Attempt) -> str:
    v = attempt.verdict
    if v is None:
        return "?"
    return ", ".join([*v.problems(), *(["text_added"] if v.text_added else [])]) or "?"


QUAD_GROW = 4  # px around a turned or distorted box still erased (antialiased letter edges)


def _quad_mask(quad, x0: int, y0: int, shape: tuple[int, int]) -> np.ndarray:
    """The inside of a region's turned or distorted box on a crop starting at (x0, y0)."""
    inside = np.zeros(shape, np.uint8)
    points = np.array([[round(x - x0), round(y - y0)] for x, y in quad], np.int32)
    cv2.fillPoly(inside, [points], 255)
    return cv2.dilate(inside, np.ones((2 * QUAD_GROW + 1,) * 2, np.uint8)) > 0


def _paste(canvas: SliceCanvas, region: ReviewRegion, patch: StripPatch) -> None:
    """An erase written back; a turned or distorted box only changes what lies inside it (the
    neighbouring text its bounding rectangle reaches over stays)."""
    ox, oy = patch.origin
    mask = patch.mask
    if region.quad is not None:
        mask = np.where(_quad_mask(region.quad, ox, oy, mask.shape[:2]), mask, 0).astype(mask.dtype)
    canvas.paste(oy, ox, patch.image, mask)


def _keep_out(region: ReviewRegion, others: list[ReviewRegion]) -> list:
    """Text of other regions inside a sound effect's box (a bubble the SFX box was drawn over):
    the checks of the SFX erase leave it out, it is that bubble's own job."""
    if not is_sfx(region):
        return []
    return [a for o in others if o.id != region.id and not is_sfx(o) and (a := _text_area(o)) is not None]


def clean_chapter(
    layout: StripLayout,
    regions: list[ReviewRegion],
    lama_factory: Callable[[], LamaInpainter],
    progress: Callable[[int, int], None] | None = None,
    eraser_factory: Callable[[], GenerativeEraser | None] | None = None,
    segmenter_factory: Callable[[], TextSegmenter | None] | None = None,
    nano_factory: Callable[[], object | None] | None = None,
    others: list[ReviewRegion] | None = None,
    force: bool = False,
    stop: Callable[[], None] | None = None,
) -> tuple[SliceCanvas, CleanReport]:
    """Erase the source text, trying the methods in turn until one passes the style-free checks
    (`inpaint.verify`): a plain fill where the background allows it, then LaMa and the generative
    model in the order that suits the region. When none passes, the best attempt is kept and the
    region is reported in `CleanReport.flagged`.

    The style guesses only choose the order and whether a fill is worth trying; the checks decide
    (every new art style broke some guess: 作品W3, 2026-11-07).

    Regions a person set to `clean_method="nano_banana"` are erased by the image model instead
    (`nano_factory`); if it fails they get the cascade like the others."""
    canvas = SliceCanvas(layout)
    nano = None
    nano_tried = False
    report = CleanReport()
    tools = _Tools(lama_factory, eraser_factory, segmenter_factory)
    # `force`: a person asked for these regions to be erased, translated or not.
    todo = [r for r in regions if (force or needs_clean(r)) and _text_area(r) is not None]
    for done, region in enumerate(todo, 1):
        area = _text_area(region)
        assert area is not None
        x0, y0, x1, y1 = (round(v) for v in area)
        job = _RegionErase(canvas, tools, region, (x0, y0, x1, y1), _keep_out(region, others or regions))
        if region.clean_method == "glow":
            # Glowing coloured lettering found by its colour (inpaint.glow); the usual erase when
            # the box holds none.
            attempt = _glow_attempt(job, tools, region)
            if attempt is not None:
                _paste(canvas, region, attempt.patch)
                report.inpainted += 1
                if progress:
                    progress(done, len(todo))
                continue
        if region.clean_method == "nano_banana" and nano_factory is not None:
            if not nano_tried:
                nano_tried = True
                try:
                    nano = nano_factory()
                except Exception:
                    log.exception("Nano Banana unavailable")
            if nano is not None:
                # Checked like the other ways (letters left, letters added); one stricter retry,
                # then the usual erase, the region flagged for a look.
                attempt = _nano_attempt(job, nano, region)
                if attempt is not None and not attempt.passed():
                    log.info("region %s: Nano Banana result rejected (%s); retrying", region.id, _why(attempt))
                    attempt = _nano_attempt(job, nano, region, strict=True)
                if attempt is not None and attempt.passed():
                    _paste(canvas, region, attempt.patch)
                    report.inpainted += 1
                    report.generated += 1
                    if progress:
                        progress(done, len(todo))
                    continue
                if attempt is not None:
                    report.flagged.append(region.id)
                    log.info("region %s: Nano Banana rejected again (%s); usual erase", region.id, _why(attempt))
        borders = panel_borders(canvas, (x0, y0, x1, y1)) if region.clean_method is None else []
        if borders:
            # Across a panel border: each panel's part erased on its own (a plain sheet above, a room
            # below: one way for the whole box flattened the room, 8화 휙, 2026-11-16); the border
            # line drawn back across the letters after.
            log.info("region %s: split at panel borders %s", region.id, borders)
            edges = [y0] + [b for band in borders for b in band] + [y1]
            panels = [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]
            limits = [0] + [b for band in borders for b in band] + [canvas.layout.height]
            for (py0, py1), (ly0, ly1) in zip(
                panels, [(limits[i], limits[i + 1]) for i in range(0, len(limits), 2)], strict=True
            ):
                if py1 - py0 < 8:
                    continue
                part = _RegionErase(
                    canvas, tools, region, (x0, py0, x1, py1), _keep_out(region, others or regions), (ly0, ly1)
                )
                chosen = _leftover_strokes(part, _cascade(part, eraser_factory, report, region, stop))
                _paste(canvas, region, chosen.patch)
            redraw_borders(canvas, (x0, y0, x1, y1), borders)
        else:
            chosen = _cascade(job, eraser_factory, report, region, stop)
            _paste(canvas, region, chosen.patch)
        if progress:
            progress(done, len(todo))
    return canvas, report
