"""Style-free checks of an erase: is any text left, and was the picture spoilt?

The erase routes (`clean.py`) guess which method suits a region from its colours, and every new
art style breaks some guess (作品W3, 2026-11-07). These checks do not guess the style:
they look at the result the way a reader would, with the models that find text, and compare the
erased area with the picture around it.

  text      the segmentation model's text probability left on the original letters (0–1)
  ghost     letter-shaped traces: the result's fine detail on the letters against the rest of
            the box, in units of the surrounding picture's fine detail (`ghost_before`: the same
            on the original, i.e. what full letters score)
  found     the text detector's best score for a text box over the region (`found_before`: on
            the original)
  shade     on a plain background only: brightness difference between where the letters were and
            the rest of the box, in units of the background's own variation (a fill one or two
            grey levels off the white leaves readable letter blocks; 2026-11-07, most white bubbles)
  stain     colour of the erased area against what its surroundings predict (a white or pink
            blob LaMa invents from a glow), grey levels after a blur
  invented  share of the erased area in colours found nowhere around it
  smear     how much flatter the box is than the picture around it (0–1). A plain area is flat
            too, so this only means something next to another result for the same region.
  moved     mean change outside the box (an erase should stay on the letters)

Calibrated on 作品W3 프롤로그 (27 regions × fill / LaMa / LaMa-box / pipeline, 2026-11-07):
text left is caught reliably; blobs mostly (missed: a half-erased dark chunk); a smudge only
relative to another result.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass

import cv2
import numpy as np

from kutoon_engine.detect.regions import Box, RegionClass, intersection

#: Text probability per pixel of an RGB patch (the segmentation model).
TextProbability = Callable[[np.ndarray], np.ndarray]
#: Text boxes found in an RGB image: (box, score) pairs (the detector).
FindText = Callable[[np.ndarray], list[tuple[Box, float]]]

LETTER_PROB = 0.5
SPILL_PROB = 0.3  # lettering (glows included) spilling over the box, kept out of "the surroundings"
RING = 24  # px of picture around the box used as its surroundings
DETAIL_SIGMA = 3.0
CHANGED = 12  # grey levels: a pixel the erase changed

# Thresholds of `Verdict.problems` (see the module docstring for the calibration).
TEXT_LEFT = 0.3
FOUND_LEFT = 0.3
GHOST_SHARE = 0.5  # of the original letters' score
GHOST_MIN = 2.0  # below this the original letters themselves hardly stand out
PLAIN = 2.0
INK_DIFF = 40.0
ECHO_MIN = 20.0  # colour distance: below this the letters hardly stood out to begin with
VISIBLE = 4.0  # grey levels: on a plain background, less than this off it cannot be read
SHADE_LIMIT = 0.45
STAIN_LIMIT = 35.0
INVENTED_LIMIT = 0.25
INVENTED_DISTANCE = 35.0
#: Text written where there was none (an image model lettering the bubble it emptied): pixels the
#: segmentation model reads as letters after the erase, that changed, on what was a plain area
#: (bubble inside, flat sky) away from the old letters. Only plain areas: on texture (railings, sea
#: spray) the model's reading moves with any redraw (6–14% of a clean 촤아아 redraw, 2026-11-10).
#: New letters right where the old ones were are `text` (letters left).
ADDED_SHARE = 0.01  # of the box
ADDED_MIN = 120  # px
FLAT = 6.0  # grey-level std over FLAT_SIZE px: a plain area
FLAT_SIZE = 15


@dataclass(frozen=True)
class Verdict:
    text: float
    ghost: float
    found: float
    stain: float
    invented: float
    smear: float
    shade: float
    moved: float
    ghost_before: float
    found_before: float
    background: float  # grey-level std of the box away from the letters (below `PLAIN`: plain)
    letters: float  # share of the box the model saw as letters before the erase
    kept: float = 0.0  # share of the ink left as it was (informative only: letters whose core is
    # the background colour, white-cored glow letters, read as kept after a good erase)
    echo: float = 0.0  # letters vs predicted background after the erase, as a share of before.
    # Informative only for now: it caught smudges (1화 #87) but misjudged clean redraws that
    # restored a line running under the letters (2026-11-07); decided with the last-resort pass.
    same: float = 0.0  # correlation of the letters' fine detail before/after: the strokes still there
    added: float = 0.0  # share of the box read as letters after the erase where there were none

    def as_dict(self) -> dict[str, float]:
        return {k: round(v, 3) for k, v in asdict(self).items()}

    @property
    def text_left(self) -> bool:
        return (
            self.text > TEXT_LEFT
            or (self.found > FOUND_LEFT and self.found >= 0.5 * self.found_before)
            or (self.ghost_before > GHOST_MIN and self.ghost > GHOST_SHARE * self.ghost_before)
            or (self.plain and self.shade > SHADE_LIMIT)
        )

    @property
    def text_added(self) -> bool:
        return self.added > ADDED_SHARE

    @property
    def blob(self) -> bool:
        return self.stain > STAIN_LIMIT or self.invented > INVENTED_LIMIT

    @property
    def plain(self) -> bool:
        return self.background < PLAIN

    def problems(self) -> list[str]:
        out = []
        if self.text_left:
            out.append("text_left")
        if self.blob:
            out.append("blob")
        return out


def _gray(image: np.ndarray) -> np.ndarray:
    return image.astype(np.float32).mean(axis=2)


def detail(image: np.ndarray) -> np.ndarray:
    """Fine detail: the image minus a blur of itself (absolute, grey levels)."""
    g = _gray(image)
    return np.abs(g - cv2.GaussianBlur(g, (0, 0), DETAIL_SIGMA))


def ring(shape: tuple[int, int], box: tuple[int, int, int, int], width: int) -> np.ndarray:
    """A band `width` px wide around `box`."""
    h, w = shape
    x0, y0, x1, y1 = box
    out = np.zeros((h, w), bool)
    out[max(0, y0 - width) : min(h, y1 + width), max(0, x0 - width) : min(w, x1 + width)] = True
    out[y0:y1, x0:x1] = False
    return out


def _clip(box: Box, shape: tuple[int, int]) -> tuple[int, int, int, int]:
    h, w = shape
    x0, y0, x1, y1 = (round(v) for v in box)
    return max(0, x0), max(0, y0), min(w, x1), min(h, y1)


def _grow(mask: np.ndarray, size: int) -> np.ndarray:
    return cv2.dilate(mask.astype(np.uint8), np.ones((size, size), np.uint8)) > 0


def best_text(found: list[tuple[Box, float]], box: Box) -> float:
    """Best score of a text box that mostly lies over `box`."""
    best = 0.0
    for det, score in found:
        area = max(1.0, (det[2] - det[0]) * (det[3] - det[1]))
        if intersection(det, box) / area >= 0.5:
            best = max(best, score)
    return best


def expected(before: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """What the surroundings predict under `hole`: a coarse diffusion fill (TELEA at quarter size).
    Only its colour is used: a blob far from it was invented."""
    h, w = hole.shape
    small = (max(8, w // 4), max(8, h // 4))
    img = cv2.resize(before, small, interpolation=cv2.INTER_AREA)
    m = cv2.resize(hole.astype(np.uint8) * 255, small, interpolation=cv2.INTER_NEAREST)
    m = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=1)
    filled = cv2.inpaint(img, m, 3, cv2.INPAINT_TELEA)
    return cv2.resize(filled, (w, h), interpolation=cv2.INTER_LINEAR)


def _ghost(d: np.ndarray, letters: np.ndarray, rest: np.ndarray, surround: float) -> float:
    if letters.sum() < 20 or rest.sum() < 20:
        return 0.0
    return max(0.0, float(d[letters].mean() - d[rest].mean())) / max(surround, 2.0)


def _invented(before: np.ndarray, after: np.ndarray, changed: np.ndarray, around: np.ndarray) -> float:
    if around.sum() < 200:
        return 0.0
    sample = before[around][:: max(1, int(around.sum()) // 8000)].astype(np.float32)
    k = min(16, len(sample))
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, _, palette = cv2.kmeans(sample, k, None, criteria, 2, cv2.KMEANS_PP_CENTERS)
    pixels = cv2.GaussianBlur(after, (0, 0), 2)[changed].astype(np.float32)[:: max(1, int(changed.sum()) // 8000)]
    nearest = np.sqrt(((pixels[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2)).min(axis=1)
    return float((nearest > INVENTED_DISTANCE).mean())


def inspect(
    before: np.ndarray,
    after: np.ndarray,
    box: Box,
    probability: TextProbability | None = None,
    find: FindText | None = None,
    letters_hint: np.ndarray | None = None,
    plain_only: bool = True,
) -> Verdict:
    """Compare a crop before and after the erase of the text in `box` (crop pixels). `letters_hint`
    (crop-sized, non-zero = letter) stands for the letters when the segmentation model sees none.
    `plain_only`: new letters are looked for on plain areas only (an SFX over textured art); a
    bubble or caption is plain itself, and new letters right over the old ones count there too."""
    shape = before.shape[:2]
    x0, y0, x1, y1 = _clip(box, shape)
    inside = np.zeros(shape, bool)
    inside[y0:y1, x0:x1] = True

    letters = np.zeros(shape, bool)
    spill = np.zeros(shape, bool)
    text = added = 0.0
    if probability is not None:
        p_before, p_after = probability(before), probability(after)
        letters = (p_before > LETTER_PROB) & inside
        spill = p_before > SPILL_PROB
        if letters.sum() >= 20:
            text = float(p_after[letters].mean())
        g = _gray(before)
        mean = cv2.blur(g, (FLAT_SIZE, FLAT_SIZE))
        flat = np.sqrt(np.maximum(cv2.blur(g * g, (FLAT_SIZE, FLAT_SIZE)) - mean * mean, 0)) < FLAT
        changed_px = np.abs(before.astype(np.int16) - after.astype(np.int16)).max(axis=2) > CHANGED
        reach = 9 if plain_only else 3
        new = (p_after > LETTER_PROB) & inside & changed_px & ~_grow(p_before > LETTER_PROB, reach)
        if plain_only:
            new &= flat & ~_grow(spill | letters, reach)
            if letters_hint is not None:
                new &= ~_grow(letters_hint > 0, reach)
        if new.sum() >= ADDED_MIN:
            added = float(new.sum()) / max(1, int(inside.sum()))
    share = float(letters.sum()) / max(1, int(inside.sum()))
    if letters.sum() < 20 and letters_hint is not None:
        letters = (letters_hint > 0) & inside

    d_after, d_before = detail(after), detail(before)
    around = ring(shape, (x0, y0, x1, y1), RING) & ~_grow(spill, 5)
    surround = float(d_before[around].mean()) if around.sum() >= 20 else 0.0
    rest = inside & ~_grow(letters, 5)
    ghost = _ghost(d_after, letters, rest, surround)
    ghost_before = _ghost(d_before, letters, rest, surround)
    smear = float(np.clip(1.0 - d_after[inside].mean() / surround, 0.0, 1.0)) if surround > 1.5 else 0.0
    shade, background = 0.0, 255.0
    away = inside & ~_grow(letters, 15)
    if away.sum() < 50:
        away = around
    if letters.sum() >= 20 and away.sum() >= 50:
        g = cv2.GaussianBlur(_gray(after), (0, 0), 1.5)
        background = float(g[away].std())
        shade = abs(float(g[letters].mean() - g[away].mean())) / (background + 1.0)
        # The segmentation model normalises its input: on a plain fill it reads ±1 grey-level
        # specks as letters. Its verdict only counts where the letters' area visibly differs.
        visible = float(np.percentile(np.abs(g[letters] - np.median(g[away])), 90))
        if background < PLAIN and visible < VISIBLE:
            text = 0.0

    diff = np.abs(before.astype(np.int16) - after.astype(np.int16)).max(axis=2)
    changed = (diff > CHANGED) & inside
    stain = invented = 0.0
    if changed.sum() >= 20:
        hole = _grow(changed | spill, 15)
        guess = cv2.GaussianBlur(expected(before, hole).astype(np.float32), (0, 0), 4)
        got = cv2.GaussianBlur(after.astype(np.float32), (0, 0), 4)
        stain = float(np.abs(got - guess).max(axis=2)[changed].mean())
        invented = _invented(before, after, changed, ring(shape, (x0, y0, x1, y1), 40) & ~_grow(changed | spill, 9))

    outside = ~inside
    moved = float(diff[outside].mean()) if outside.any() else 0.0

    found = found_before = 0.0
    if find is not None:
        found = best_text(find(after), box)
        found_before = best_text(find(before), box)
    kept, echo = _echo(before, after, letters)
    same = _same(d_before, d_after, letters & inside)
    return Verdict(
        text,
        ghost,
        found,
        stain,
        invented,
        smear,
        shade,
        moved,
        ghost_before,
        found_before,
        background,
        share,
        kept,
        echo,
        same,
        added,
    )


def _same(d_before: np.ndarray, d_after: np.ndarray, letters: np.ndarray) -> float:
    """Correlation of fine detail on the letters before and after: near 1 when the strokes are still
    there, whatever colour they were given (a redraw that only recoloured an orange SFX, 1화 #3)."""
    if letters.sum() < 50:
        return 0.0
    b, a = d_before[letters], d_after[letters]
    if b.std() < 1e-6 or a.std() < 1e-6:
        return 0.0
    return float(np.corrcoef(b, a)[0, 1])


def _echo(before: np.ndarray, after: np.ndarray, letters: np.ndarray) -> tuple[float, float]:
    """(kept, echo) of the letters. The segmentation model misses some styles entirely (orange
    outlined SFX: an unchanged redraw passed, 1화 #3) and fine-detail checks miss smudges (LaMa's
    blurred letter shapes on a tinted caption box, 1화 #87). `echo`: how far the result, blurred,
    is from what the surroundings predict where the letters were, as a share of how far the
    letters themselves were. Per pixel against that prediction, not against a band's mean colour:
    a band straddling two backgrounds (a banner's edge) made a clean redraw read as letters."""
    if letters.sum() < 20:
        return 0.0, 0.0
    hole = _grow(letters, 9)
    guess = cv2.GaussianBlur(expected(before, hole).astype(np.float32), (0, 0), 3)
    b = cv2.GaussianBlur(before.astype(np.float32), (0, 0), 3)
    a = cv2.GaussianBlur(after.astype(np.float32), (0, 0), 3)
    far_before = np.linalg.norm(b[letters] - guess[letters], axis=1)
    # The ink: letter pixels far from the predicted background (the masks also cover soft edges
    # and gaps inside letters, which a good erase leaves as they were).
    ink = letters.copy()
    ink[letters] = far_before > INK_DIFF
    diff = np.abs(before.astype(np.int16) - after.astype(np.int16)).max(axis=2)
    kept = float((diff[ink] <= CHANGED).mean()) if ink.sum() >= 20 else 0.0
    if far_before.mean() < ECHO_MIN:
        return kept, 0.0
    far_after = np.linalg.norm(a[letters] - guess[letters], axis=1)
    return kept, float(far_after.mean() / far_before.mean())


def detector_finder(detector, min_score: float = 0.2) -> FindText:
    """`FindText` from an `RtDetrDetector`: text boxes only (not bubble outlines)."""
    from PIL import Image

    def find(image: np.ndarray) -> list[tuple[Box, float]]:
        dets = detector.detect([Image.fromarray(image)], min_score)[0]
        return [(d.box, d.score) for d in dets if d.label is not RegionClass.BUBBLE]

    return find
