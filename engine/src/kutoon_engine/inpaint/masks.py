"""Text masks from boxes (the detector gives boxes, not pixel masks)."""

from __future__ import annotations

import cv2
import numpy as np

GLYPH_DIFF = 30  # colour distance from the background that counts as ink (catches anti-aliased edges)
GLYPH_GROW = 3  # px dilation iterations around glyphs
HALO_PAD = 3  # rings added past the halo
HALO_DIFF = 1.5  # a ring around glyphs this close to the background (mean, 0–255) is background
SURFACE_RING = 6  # px of background around the glyphs the colour surface is fitted on
GLOW_NEAR = 8  # px right around the hole checked for a leftover glow
GLOW_FAR = 20  # px out to which the reference background is fitted
GLOW_LIMIT = 4.0  # mean deviation (0–255) right around the hole that means a glow is left
SURFACE_RESIDUAL = 4.0  # std (0–255) of the fit's error above which the background is not smooth
UNIFORM_STD = 14.0  # background std below which a solid fill is safe
BOX_GROW = 6  # px around a free-text box for LaMa


def border_stats(patch: np.ndarray) -> tuple[np.ndarray, float]:
    """Median colour and spread of a patch's outer ring (the background around the text)."""
    ring = np.concatenate([patch[0], patch[-1], patch[:, 0], patch[:, -1]]).astype(np.float32)
    median = np.median(ring, axis=0)
    spread = float(np.abs(ring - median).max(axis=1).std())
    return median, spread


def paper_spread(patch: np.ndarray, background: np.ndarray) -> float:
    """Spread of the background-coloured part of a patch's outer ring only: a flat bubble whose
    box edge also runs over artwork (a bubble open at the top of a panel) scores ~0; a gradient
    bubble keeps its spread."""
    ring = np.concatenate([patch[0], patch[-1], patch[:, 0], patch[:, -1]]).astype(np.float32)
    deviation = np.abs(ring - background.astype(np.float32)).max(axis=1)
    paper = deviation[deviation <= GLYPH_DIFF]
    return float(paper.std()) if paper.size >= 20 else float("inf")


def glyph_mask(image: np.ndarray, box: tuple[int, int, int, int]) -> tuple[np.ndarray, np.ndarray, float]:
    """Pixels inside `box` that differ from the box's background colour, slightly grown.

    Returns (mask uint8 0/255 over the whole image, background colour, background spread).
    """
    x0, y0, x1, y1 = box
    patch = image[y0:y1, x0:x1]
    background, spread = border_stats(patch)
    diff = np.abs(patch.astype(np.int16) - background.astype(np.int16)).max(axis=2)
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[y0:y1, x0:x1] = (diff > GLYPH_DIFF).astype(np.uint8) * 255
    mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=GLYPH_GROW)
    return mask, background, spread


def within_background(
    image: np.ndarray, mask: np.ndarray, box: tuple[int, int, int, int], background: np.ndarray
) -> np.ndarray:
    """`mask` limited to the plain area the text sits on: background-coloured pixels connected to
    the box's edge, plus what they enclose (the glyphs). Dark marks reached only through other
    artwork — handwriting on the window next to a bubble (1_1화 #69/#70) — are not erased."""
    x0, y0, x1, y1 = box
    diff = np.abs(image.astype(np.int16) - background.astype(np.int16)).max(axis=2)
    plain = (diff <= GLYPH_DIFF).astype(np.uint8)
    _count, labels = cv2.connectedComponents(plain)
    edge = np.concatenate([labels[y0, x0:x1], labels[y1 - 1, x0:x1], labels[y0:y1, x0], labels[y0:y1, x1 - 1]])
    edge = edge[edge > 0]
    if edge.size == 0:
        return mask
    ids, hits = np.unique(edge, return_counts=True)
    keep = np.isin(labels, ids[hits >= max(3, hits.max() * 0.2)])
    # Glyphs are holes in the plain area: fill what the plain area encloses.
    outside = (~keep).astype(np.uint8)
    reach = np.zeros((outside.shape[0] + 2, outside.shape[1] + 2), np.uint8)
    flood = outside.copy()
    h, w = outside.shape
    for x in range(w):
        for y in (0, h - 1):
            if flood[y, x] == 1:
                cv2.floodFill(flood, reach, (x, y), 2)
    for y in range(h):
        for x in (0, w - 1):
            if flood[y, x] == 1:
                cv2.floodFill(flood, reach, (x, y), 2)
    area = keep | (flood == 1)
    area = cv2.dilate(area.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=GLYPH_GROW) > 0
    return np.where(area, mask, 0).astype(np.uint8)


def grow_halo(image: np.ndarray, mask: np.ndarray, background: np.ndarray, limit: int = 12) -> np.ndarray:
    """`mask` grown over the glow or outline around the glyphs (white halo around black letters on
    a tinted bubble): ring by ring, as long as the ring still differs from the background. A fill
    started from the halo instead paints letter-shaped white blobs (作品W3作品W3 프롤로그 #7, 2026-11-07)."""
    out = (mask > 0).astype(np.uint8)
    if not out.any():
        return mask
    kernel = np.ones((3, 3), np.uint8)
    diff = np.abs(image.astype(np.int16) - background.astype(np.int16)).max(axis=2)
    for _ in range(limit):
        grown = cv2.dilate(out, kernel)
        ring = (grown > 0) & (out == 0)
        if not ring.any() or float(diff[ring].mean()) <= HALO_DIFF:
            break
        out = grown
    # A few more rings: the halo's soft edge. Its last one or two grey levels, left in place,
    # outlined every letter on white bubbles (regression set, 2026-11-07); the fill reproduces
    # the background there exactly, so erasing a little too much costs nothing.
    out = cv2.dilate(out, kernel, iterations=HALO_PAD)
    return (out * 255).astype(np.uint8)


def smooth_fill(image: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Fill the masked glyphs with the background around them.

    Bubble and plain backgrounds are flat or a gentle gradient: a quadratic colour surface fitted
    on the background ring reproduces them exactly (inpainting from the edges smeared streaks
    across a white-to-lavender bubble, 作品W3作品W3 프롤로그 #7). When the ring is not that smooth,
    the glyphs are inpainted from their edges (follows a slight tint, unlike one median colour
    that left faint letter-shaped blocks; 1_1화 #69)."""
    hole = (mask > 0).astype(np.uint8)
    if not hole.any():
        return image.copy()
    fitted = surface_fill(image, hole)
    return fitted if fitted is not None else cv2.inpaint(image, hole, 3, cv2.INPAINT_TELEA)


def glow_left(image: np.ndarray, hole: np.ndarray) -> float:
    """How far (mean, 0–255) the pixels right around the hole stray from the background surface
    fitted further out: a soft glow fading past the halo (pink 하아, 作品W3作品W3 프롤로그 #23/#26)
    shows here and would be filled into blotches."""
    hole = (hole > 0).astype(np.uint8)
    k = np.ones((3, 3), np.uint8)
    near = (cv2.dilate(hole, k, iterations=GLOW_NEAR) > 0) & (hole == 0)
    far = (cv2.dilate(hole, k, iterations=GLOW_FAR) > 0) & ~(cv2.dilate(hole, k, iterations=GLOW_NEAR) > 0)
    fit = _fit_surface(image, far)
    if fit is None or not near.any():
        return 0.0
    predict, _ = fit
    ys, xs = np.nonzero(near)
    return float(np.abs(predict(ys, xs) - image[ys, xs].astype(np.float64)).max(axis=1).mean())


def _fit_surface(image: np.ndarray, ring: np.ndarray):
    """(predict(ys, xs) → colours, residual std) of a quadratic colour surface fitted on `ring`."""
    ys, xs = np.nonzero(ring)
    if len(ys) < 50:
        return None
    cy, cx = float(ys.mean()), float(xs.mean())
    scale = float(max(ys.std(), xs.std(), 1.0))

    def basis(y: np.ndarray, x: np.ndarray) -> np.ndarray:
        u, v = (x.astype(np.float64) - cx) / scale, (y.astype(np.float64) - cy) / scale
        return np.stack([np.ones_like(u), u, v, u * u, u * v, v * v], axis=1)

    a = basis(ys, xs)
    values = image[ys, xs].astype(np.float64)
    coef, *_ = np.linalg.lstsq(a, values, rcond=None)
    residual = float(np.abs(a @ coef - values).max(axis=1).std())
    return (lambda y, x: basis(y, x) @ coef), residual


def art_from_outside(image: np.ndarray, background: np.ndarray, grow: int = 2) -> np.ndarray:
    """Marks that reach the crop's edge without crossing the bubble's paper, slightly grown: artwork
    coming into the text box (a hat, the panel's edge under a bubble open at the top, E06 #20/#23),
    not the letters the paper surrounds."""
    diff = np.abs(image[..., :3].astype(np.int16) - background[:3].astype(np.int16)).max(axis=2)
    ink = (diff > GLYPH_DIFF).astype(np.uint8)
    _count, labels = cv2.connectedComponents(ink)
    edge = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    outside = np.isin(labels, edge[edge > 0]) & (ink > 0)
    return cv2.dilate(outside.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=grow) > 0


def surface_fill(image: np.ndarray, hole: np.ndarray) -> np.ndarray | None:
    """The hole filled with a quadratic colour surface fitted on the background ring around it, or
    None when that ring is not smooth (texture, sparkles, linework): only then is a fill exact."""
    hole = (hole > 0).astype(np.uint8)
    ring = (cv2.dilate(hole, np.ones((3, 3), np.uint8), iterations=SURFACE_RING) > 0) & (hole == 0)
    ys, xs = np.nonzero(ring)
    if len(ys) < 50:
        return None
    hy, hx = np.nonzero(hole)
    # Normalised coordinates keep the least squares well conditioned.
    cy, cx = float(ys.mean()), float(xs.mean())
    scale = float(max(ys.std(), xs.std(), 1.0))

    def basis(y: np.ndarray, x: np.ndarray) -> np.ndarray:
        u, v = (x - cx) / scale, (y - cy) / scale
        return np.stack([np.ones_like(u), u, v, u * u, u * v, v * v], axis=1)

    a = basis(ys.astype(np.float64), xs.astype(np.float64))
    values = image[ys, xs].astype(np.float64)
    coef, *_ = np.linalg.lstsq(a, values, rcond=None)
    error = np.abs(a @ coef - values).max(axis=1)
    if float(error.std()) > SURFACE_RESIDUAL:
        return None  # textured or patterned: not a smooth background
    # Refit without the ring's outliers: the letters' anti-aliased fringe left in the ring pulled
    # the fill a grey level or two off the white, which shows as faint letter blocks (most white
    # bubbles of 作品W3作品W3 1–3화, found by the regression set's checks, 2026-11-07).
    for _ in range(3):
        keep = error <= max(1.0, 1.5 * float(np.median(error)))
        if keep.sum() < max(50, len(error) // 2):
            break
        coef, *_ = np.linalg.lstsq(a[keep], values[keep], rcond=None)
        error = np.abs(a @ coef - values).max(axis=1)
    out = image.copy()
    # Rounded, not truncated: 254.8 cut to 254 left letter blocks one level off a white bubble.
    filled = np.rint(basis(hy.astype(np.float64), hx.astype(np.float64)) @ coef)
    out[hy, hx] = np.clip(filled, 0, 255).astype(np.uint8)
    return out


def box_mask(shape: tuple[int, int], box: tuple[int, int, int, int], grow: int = BOX_GROW) -> np.ndarray:
    """The whole box (plus a margin): stylized SFX have outlines and shadows a colour test would miss."""
    x0, y0, x1, y1 = box
    mask = np.zeros(shape, np.uint8)
    mask[max(0, y0 - grow) : y1 + grow, max(0, x0 - grow) : x1 + grow] = 255
    return mask


OUTLINE_LUM = 205  # near-white outline drawn around webtoon lettering
OUTLINE_SAT = 0.22


def lettering_mask(image: np.ndarray, box: tuple[int, int, int, int], grow: int = 3) -> np.ndarray | None:
    return lettering_mask_info(image, box, grow)[0]


def _enclosed(free: np.ndarray) -> np.ndarray:
    """Pixels of `free` (uint8 0/1) that a flood from the patch border cannot reach."""
    h, w = free.shape
    reach = np.zeros((h + 2, w + 2), np.uint8)
    flood = free.copy()
    for x in range(w):
        for y in (0, h - 1):
            if flood[y, x] == 1:
                cv2.floodFill(flood, reach, (x, y), 2)
    for y in range(h):
        for x in (0, w - 1):
            if flood[y, x] == 1:
                cv2.floodFill(flood, reach, (x, y), 2)
    return (flood == 1).astype(np.uint8)


def stroke_letters(patch: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """(core, full): the lettering's saturated strokes plus what they enclose (e.g. a white or
    dotted fill inside teal outlines), and that plus the light outline hugging the strokes.
    None when the box has no dominant saturated colour."""
    strokes = ink_strokes(patch)
    if strokes is None:
        return None
    strokes = cv2.morphologyEx(strokes, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    letters = (strokes > 0) | (_enclosed((strokes == 0).astype(np.uint8)) > 0)
    # A light outline hugging the strokes (white around red SFX) belongs to the lettering too:
    # light pixels within about one stroke width of them. Light background further away stays.
    dist = cv2.distanceTransform(strokes, cv2.DIST_L2, 3)
    width = 2.0 * float(np.percentile(dist[strokes > 0], 90)) if strokes.any() else 0.0
    reach = min(MAX_REACH, max(3, round(width * 1.2)))
    rgb = patch.astype(np.float32) / 255
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    lum = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) * 255
    light = (lum >= 170) & (sat <= 0.3)
    near = cv2.dilate(strokes, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1, 2 * reach + 1))) > 0
    return letters.astype(np.uint8), (letters | (light & near)).astype(np.uint8)


#: The white-outline reading is distrusted when it covers this much of the box while the
#: lettering's own colour covers far less: the "outline" is then a light background.
OUTLINE_BACKGROUND = 0.6
DARK_LUM = 90
MAX_REACH = 24  # px: how far an outline or glow may extend from the strokes (bounds the kernel size)
DARK_SHARE = 0.05


def lettering_mask_info(
    image: np.ndarray, box: tuple[int, int, int, int], grow: int = 3
) -> tuple[np.ndarray | None, str]:
    """Just the lettering inside `box`, for SFX and captions drawn on the artwork.

    Webtoon lettering has a near-white outline: the outline pixels plus everything they enclose
    (the coloured strokes) are the text; the artwork around it (hair lines, shading) stays, so
    LaMa only repaints the glyphs instead of smearing the whole box (user report 2026-11-05).
    Without a clear outline, the strokes in the lettering's own saturated colour are used.
    Returns a uint8 0/255 mask over the whole image, or None when no lettering shape is found
    (the caller then erases the whole box as before).
    """
    x0, y0, x1, y1 = box
    patch = image[y0:y1, x0:x1]
    if patch.size == 0:
        return None, "outline"
    rgb = patch.astype(np.float32) / 255
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    lum = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) * 255
    area = patch.shape[0] * patch.shape[1]

    outline = ((lum >= OUTLINE_LUM) & (sat <= OUTLINE_SAT)).astype(np.uint8)
    outline = cv2.morphologyEx(outline, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    text: np.ndarray | None = None
    if outline.sum() > area * 0.02:
        # Everything the outline encloses: flood the non-outline area from the box border;
        # what the flood cannot reach is inside the letters.
        free = (outline == 0).astype(np.uint8)
        reach = np.zeros((patch.shape[0] + 2, patch.shape[1] + 2), np.uint8)
        flood = free.copy()
        for x in range(patch.shape[1]):
            for y in (0, patch.shape[0] - 1):
                if flood[y, x] == 1:
                    cv2.floodFill(flood, reach, (x, y), 2)
        for y in range(patch.shape[0]):
            for x in (0, patch.shape[1] - 1):
                if flood[y, x] == 1:
                    cv2.floodFill(flood, reach, (x, y), 2)
        enclosed = (flood == 1).astype(np.uint8)
        candidate = ((outline > 0) | (enclosed > 0)).astype(np.uint8)
        # Keep the components that hold some enclosed (inked) area: stray white highlights
        # of the artwork (skin, shirt) are outline-coloured but enclose nothing.
        count, labels = cv2.connectedComponents(candidate)
        keep = np.zeros_like(candidate)
        for label in range(1, count):
            part = labels == label
            if enclosed[part].sum() >= max(12, part.sum() * 0.08):
                keep[part] = 1
        if keep.sum() > area * 0.02:
            text = keep
    # "outline": white-outlined lettering; "strokes": no outline, the saturated strokes only;
    # "fill": dark-coloured outlines with a light fill on a light background (see below).
    mode = "outline" if text is not None else "strokes"
    # Lettering drawn in a dark colour with a light fill on a light background (teal outlines,
    # white dotted fill, pale flowers behind; 2026-11-06): the "outline" found above is the
    # background, and erasing it repaints the whole box into a blur. Use the coloured strokes
    # and their fill instead.
    letters = stroke_letters(patch)
    if (
        text is not None
        and letters is not None
        and text.sum() > area * OUTLINE_BACKGROUND
        and letters[0].sum() < text.sum() * 0.6
        # Dark ink (shadows, dark outlines of red SFX) is unsaturated and the stroke mask would
        # leave it behind: only switch when the box has almost none.
        and float((lum < DARK_LUM).mean()) < DARK_SHARE
    ):
        text, mode = letters[1], "fill"
        outline = np.zeros_like(outline)
    # The strokes in the lettering's own saturated colour (red / blue SFX) are always added:
    # on dark art a thin outline may not close, and the strokes must not be left behind.
    strokes = ink_strokes(patch)
    if strokes is not None and mode == "strokes":
        # No outline: the colour is all there is. Gradient lettering (pink into purple) spans more
        # than one hue, and a dark glow around it is part of the lettering too (1_1화 #100/#102).
        strokes = ((strokes > 0) | (gradient_strokes(patch) > 0)).astype(np.uint8)
        strokes = ((strokes > 0) | (dark_glow(patch, strokes, lum) > 0)).astype(np.uint8)
    if strokes is not None:
        text = strokes if text is None else ((text > 0) | (strokes > 0)).astype(np.uint8)
    if text is None or text.sum() > area * 0.85:
        return None, mode
    # The outline's soft, anti-aliased edge (light but not white) right next to it belongs to it.
    near = cv2.dilate(outline, np.ones((3, 3), np.uint8), iterations=2) > 0
    soft = (lum >= 150) & (sat <= 0.3) & near
    text = ((text > 0) | soft).astype(np.uint8)
    # Close the gaps between strokes (counters, the space inside 비/텁): small islands of artwork
    # left between masked strokes make LaMa rebuild blotches from the lettering's edges.
    # (Less in fill mode: there the gaps are artwork seen between the letters, not counters.)
    k = max(5, round(min(patch.shape[:2]) * (0.05 if mode == "fill" else 0.12))) | 1
    text = cv2.morphologyEx(text, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    # Grow with the lettering's size: big SFX have thick, blurred edges.
    grow = max(grow, round(min(patch.shape[:2]) * 0.03))
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[y0:y1, x0:x1] = text * 255
    return cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=grow), mode


def gradient_strokes(patch: np.ndarray) -> np.ndarray:
    """Saturated pixels within the narrowest hue arc (at most 70 of 180) holding 85% of them:
    lettering painted in a gradient of neighbouring hues. Empty when the colours are scattered."""
    rgb = patch.astype(np.float32) / 255
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    strong = (sat > 0.35) & (mx > 0.2)
    out = np.zeros(patch.shape[:2], np.uint8)
    if strong.sum() < patch.shape[0] * patch.shape[1] * 0.02:
        return out
    h = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)[..., 0].astype(np.int32)
    hist = np.bincount(h[strong], minlength=180).astype(np.float64)
    total, best = hist.sum(), None
    doubled = np.concatenate([hist, hist])
    for width in range(10, 71, 5):
        sums = np.convolve(doubled, np.ones(width), "valid")[:180]
        start = int(np.argmax(sums))
        if sums[start] >= 0.85 * total:
            best = (start, width)
            break
    if best is None:
        return out
    start, width = best
    inside = ((h - start) % 180) < width
    out[strong & inside] = 1
    return out


def dark_glow(patch: np.ndarray, strokes: np.ndarray, lum: np.ndarray) -> np.ndarray:
    """Dark pixels hugging the strokes (a black glow or drop shadow around coloured lettering),
    clearly darker than the background at the box's edge."""
    # Strokes covering most of the box are a coloured background, not lettering: no glow to find
    # (and their "stroke width" would make a huge kernel: a test run once ran out of memory).
    if not strokes.any() or strokes.mean() > 0.5:
        return np.zeros_like(strokes)
    border = np.concatenate([lum[0], lum[-1], lum[:, 0], lum[:, -1]])
    dist = cv2.distanceTransform(strokes, cv2.DIST_L2, 3)
    width = 2.0 * float(np.percentile(dist[strokes > 0], 90))
    reach = min(MAX_REACH, max(3, round(width * 1.5)))
    near = cv2.dilate(strokes, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1, 2 * reach + 1))) > 0
    return ((lum < float(np.median(border)) - 35) & near).astype(np.uint8)


def ink_strokes(patch: np.ndarray, hue: float | None = None) -> np.ndarray | None:
    """Pixels in the box's dominant saturated hue (the SFX colour) — or in `hue` when given —
    or None if there are none."""
    rgb = patch.astype(np.float32) / 255
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    strong = (sat > 0.45) & (mx > 0.2)
    h = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)[..., 0].astype(np.float32)
    if hue is None:
        if strong.sum() < patch.shape[0] * patch.shape[1] * 0.02:
            return None
        hue = float(np.median(h[strong]))
    dist = np.minimum(np.abs(h - hue), 180 - np.abs(h - hue))
    return (strong & (dist < 14)).astype(np.uint8)


def ink_hue(patch: np.ndarray) -> float | None:
    rgb = patch.astype(np.float32) / 255
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    strong = (sat > 0.45) & (mx > 0.2)
    if strong.sum() < patch.shape[0] * patch.shape[1] * 0.02:
        return None
    return float(np.median(cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)[..., 0][strong]))


def leftover(before: np.ndarray, after: np.ndarray, mask: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """How much lettering survived an erase: SFX-coloured strokes still there, or outline-white
    specks left inside the erased area (LaMa sometimes rebuilds them from the surroundings)."""
    ink = leftover_ink(before, after, box)
    region = mask > 0
    if not region.any():
        return ink
    rgb = after.astype(np.float32) / 255
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    lum = (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) * 255
    surround = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=6) > 0
    ring = surround & ~region
    # White specks count only where the surroundings are not white themselves.
    base = float(((lum >= OUTLINE_LUM) & (sat <= OUTLINE_SAT))[ring].mean()) if ring.any() else 0.0
    specks = float(((lum >= OUTLINE_LUM) & (sat <= OUTLINE_SAT))[region].mean())
    # A dull blotch in the lettering's hue (LaMa rebuilding the strokes in a darker shade):
    # count pixels of that hue even at low saturation, beyond what the surroundings have.
    x0, y0, x1, y1 = box
    hue = ink_hue(before[y0:y1, x0:x1])
    if hue is not None and ring.any():
        h = cv2.cvtColor(after, cv2.COLOR_RGB2HSV)[..., 0].astype(np.float32)
        tinted = (np.minimum(np.abs(h - hue), 180 - np.abs(h - hue)) < 14) & (sat > 0.25) & (mx > 0.15)
        ink = max(ink, float(tinted[region].mean()) - float(tinted[ring].mean()) - 0.01)
    # A blotch: the repaint is much busier than the artwork right around it.
    noise = 0.0
    if ring.any():
        busy_in = float(lum[region].std())
        busy_ring = float(lum[ring].std())
        noise = max(0.0, (busy_in - 1.6 * busy_ring - 6) / 100)
    return max(ink, specks - base - 0.02, noise)


def leftover_ghost(before: np.ndarray, after: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """Share of the original strokes still faintly tinted in the lettering's hue (a pale ghost of
    the letters that `leftover_ink`'s saturation threshold does not see)."""
    x0, y0, x1, y1 = box
    hue = ink_hue(before[y0:y1, x0:x1])
    if hue is None:
        return 0.0
    old = ink_strokes(before[y0:y1, x0:x1], hue)
    if old is None or old.sum() == 0:
        return 0.0
    patch = after[y0:y1, x0:x1]
    rgb = patch.astype(np.float32) / 255
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    h = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)[..., 0].astype(np.float32)
    faint = (np.minimum(np.abs(h - hue), 180 - np.abs(h - hue)) < 14) & (sat > 0.12)
    return float((faint & (old > 0)).sum()) / float(old.sum())


def leftover_ink(before: np.ndarray, after: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """Share of the box's SFX-coloured strokes still present after inpainting (0 = all gone)."""
    x0, y0, x1, y1 = box
    hue = ink_hue(before[y0:y1, x0:x1])
    if hue is None:
        return 0.0
    old = ink_strokes(before[y0:y1, x0:x1], hue)
    if old is None or old.sum() == 0:
        return 0.0
    new = ink_strokes(after[y0:y1, x0:x1], hue)  # the lettering's own colour, not the new background's
    return 0.0 if new is None else float((new & old).sum()) / float(old.sum())
