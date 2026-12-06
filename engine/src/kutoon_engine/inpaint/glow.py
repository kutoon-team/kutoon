"""Glowing coloured lettering over a defocused background (作品W3 8화 뷰르르륵: magenta strokes, a
lilac glow, black tips, a blurred room behind; 2026-11-15).

The usual erase found no letters and repainted the whole box; Nano Banana refused the panel. Here
the letters are found by their colour and only they are repaired:

* the letters' colour: the main chroma direction (Lab a,b) of the strongly coloured pixels in the
  box, away from the background's; `key` = how far a pixel goes that way;
* strokes: strong `key` (or dark, non-brown tips) grown into the faint glow, then the glow itself:
  any tint that way against the background seen farther away, touching the strokes;
* fill: LaMa gives the structure (a shape the glow lay over comes back), a harmonic membrane from
  the clean surroundings the colour and lightness: LaMa alone continued the glow as a pink lane;
* next to real line art (brown outlines) the picture is kept and only the tint taken off.
"""

from __future__ import annotations

import cv2
import numpy as np

from kutoon_engine.inpaint.blend import membrane

K3 = np.ones((3, 3), np.uint8)
STRONG = 11.5  # chroma along the letters' colour, from neutral grey: surely letter
CORE = 6.5  # the strokes' own soft edge (both calibrated on 뷰르르륵: min(R,B)−G > 12 and > 2)
FAINT = 3.0  # the faint glow, against the background seen farther away
MIN_STROKE = 150  # px of a strong component
CHAIN = 12  # px: strokes this close belong to the same lettering
MAIN_SHARE = 0.25  # a separate group of strokes kept when at least this share of the main one
OFF_HUE = 6.0  # chroma units off the letters' hue line still counted as their colour
FIGURE = 25  # px around the picture's brown outlines: inside a drawn figure
SKIN_B = 6.0  # Lab b above neutral: a warm colour (skin) that is not a cool glow
DARK = 110  # lightness (RGB weighted): a dark tip or line
FAR = 30  # px: background measured beyond this from the strokes
NEAR_ART = 14  # px around line art kept (tint removed only)
TILE, STEP = 600, 400  # LaMa windows along the lettering's long side


class NoGlow(ValueError):
    """No coloured lettering found in the box."""


def _lum(f: np.ndarray) -> np.ndarray:
    return 0.3 * f[..., 0] + 0.59 * f[..., 1] + 0.11 * f[..., 2]


def _grow(seed: np.ndarray, allowed: np.ndarray, steps: int = 60) -> np.ndarray:
    out = seed.astype(np.uint8)
    allowed = allowed.astype(np.uint8)
    for _ in range(steps):
        nxt = (cv2.dilate(out, K3) & allowed) | out
        if (nxt == out).all():
            break
        out = nxt
    return out > 0


def _smooth_fill(values: np.ndarray, known: np.ndarray, sigmas=(40, 90, 200)) -> np.ndarray:
    """Normalised convolution of `values` (H×W×C) from `known`, wider where nothing is near."""
    w = known.astype(np.float32)
    out = np.zeros_like(values, dtype=np.float32)
    have = np.zeros(known.shape, bool)
    for sigma in sigmas:
        den = cv2.GaussianBlur(w, (0, 0), sigma)
        ok = (den > 0.1) & ~have
        for c in range(values.shape[2]):
            num = cv2.GaussianBlur(values[..., c] * w, (0, 0), sigma)
            out[..., c][ok] = (num / np.maximum(den, 1e-4))[ok]
        have |= ok
    if known.any():
        for c in range(values.shape[2]):
            out[..., c][~have] = np.median(values[..., c][known])
    return out


def _lama_tiled(lama, image: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """LaMa on overlapping windows along the long side, blended linearly (fixed tiles left seams)."""
    vertical = image.shape[0] >= image.shape[1]
    img, msk = (image, mask) if vertical else (image.transpose(1, 0, 2), mask.T)
    n = img.shape[0]
    acc = np.zeros(img.shape, np.float32)
    weight = np.zeros(img.shape[:2], np.float32)
    starts = list(range(0, max(1, n - TILE) + 1, STEP))
    if starts[-1] + TILE < n:
        starts.append(n - TILE)
    for y0 in starts:
        y1 = min(n, y0 + TILE)
        part = np.ascontiguousarray(img[y0:y1])
        sub = np.ascontiguousarray(msk[y0:y1])
        res = lama.inpaint(part, sub) if sub.any() else part
        idx = np.arange(y1 - y0)
        w = np.minimum(np.minimum(idx + 1, (y1 - y0) - idx) / 100.0, 1.0).astype(np.float32)[:, None]
        acc[y0:y1] += res.astype(np.float32) * w[..., None]
        weight[y0:y1] += w
    out = acc / np.maximum(weight, 1e-6)[..., None]
    return out if vertical else out.transpose(1, 0, 2)


def glow_erase(crop: np.ndarray, box: tuple[int, int, int, int], lama) -> tuple[np.ndarray, np.ndarray]:
    """(result, mask 0/255 of the pixels to write) with the glowing lettering in `box` (crop px)
    removed. Raises NoGlow when the box holds no coloured lettering."""
    f = crop.astype(np.float32)
    h, w = crop.shape[:2]
    x0, y0, x1, y1 = box
    inside = np.zeros((h, w), bool)
    inside[max(0, y0) : y1, max(0, x0) : x1] = True
    lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
    lum = _lum(f)

    # The letters' colour: against the background around the box, the main chroma direction of
    # the strongly coloured pixels inside it.
    rough_bg = _smooth_fill(lab, ~inside)
    d = lab[..., 1:] - rough_bg[..., 1:]
    norm = np.linalg.norm(d, axis=2)
    coloured = inside & (norm > 25)
    if coloured.sum() < MIN_STROKE:
        raise NoGlow("框里没有找到彩色发光字")
    u = np.median(d[coloured] / norm[coloured][:, None], axis=0)
    u /= max(float(np.linalg.norm(u)), 1e-6)
    # From neutral grey, not from the background estimate (too rough before the letters are
    # known): a warm beige background is then below zero, like min(R,B)−G for magenta.
    key = (lab[..., 1:] - 128) @ u

    # Dark tips of the letters are black or coloured-black; the picture's outlines are brown (blue
    # well below green).
    blue_over_green = f[..., 2] >= f[..., 1] - 5
    letter_dark = (lum < DARK) & blue_over_green
    line_art = (lum < DARK) & ~blue_over_green
    strong = cv2.morphologyEx((inside & (key > STRONG)).astype(np.uint8), cv2.MORPH_OPEN, K3)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(strong, 8)
    seed = np.zeros((h, w), bool)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] >= MIN_STROKE:
            seed |= labels == i
    if not seed.any():
        raise NoGlow("框里没有找到彩色发光字")
    # The lettering is one chain of strokes: groups of them far from the main one are something else
    # in the same colour (a pink ear in the box, 2026-11-15).
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        cv2.dilate(seed.astype(np.uint8), K3, iterations=CHAIN), 8
    )
    if count > 2:
        sizes = [int((seed & (labels == i)).sum()) for i in range(1, count)]
        biggest = max(sizes)
        seed &= np.isin(labels, [i + 1 for i, n in enumerate(sizes) if n >= MAIN_SHARE * biggest])
    # Along the letters' hue, not just its general direction: pink skin (a+16, b+13) lies that way
    # too from a lilac glow (a+9, b−4) but much farther off its hue line (뷰르르륵's ear, 2026-11-15).
    chroma = lab[..., 1:] - 128
    off_hue = np.abs(chroma @ np.array([-u[1], u[0]]))
    # Only warm colours inside drawn figures are judged off-hue (skin within its outlines); the glow
    # crossing a warm background keeps (it is warm there too).
    skin_like = (chroma[..., 1] > SKIN_B) & (off_hue > OFF_HUE)
    figure = cv2.dilate(((lum < DARK) & ~(f[..., 2] >= f[..., 1] - 5)).astype(np.uint8), K3, iterations=FIGURE) > 0
    on_hue = ~(skin_like & figure)
    core = _grow(seed, ((key > CORE) & on_hue) | letter_dark)

    # The glow: any tint towards the letters' colour against the background seen farther away.
    far = ~(cv2.dilate(core.astype(np.uint8), K3, iterations=FAR) > 0)
    bg = _smooth_fill(lab, far)
    # Any part of the letters' colour, each Lab axis on its own: the pale halo fades towards
    # white and is only a little redder, or a little bluer, than the background.
    toward = (lab[..., 1:] - bg[..., 1:]) * np.sign(u)
    tint = (toward[..., 0] > FAINT) | (toward[..., 1] > FAINT + 1)
    glow = _grow(core, tint & on_hue & ~line_art)
    hole = cv2.dilate(glow.astype(np.uint8), K3, iterations=2) > 0
    hole &= ~line_art | core
    near_art = cv2.dilate(line_art.astype(np.uint8), K3, iterations=NEAR_ART) > 0
    strokes = cv2.dilate(core.astype(np.uint8), K3, iterations=4) > 0
    tinted_only = hole & near_art & ~strokes
    hole &= ~tinted_only

    out = f.copy()
    if hole.any():
        ring = (cv2.dilate(hole.astype(np.uint8), K3, iterations=3) > 0) & ~hole
        smooth = membrane(f, hole, ring)
        drawn = _lama_tiled(lama, crop, hole.astype(np.uint8) * 255)
        lo_d, lo_s = cv2.GaussianBlur(drawn, (0, 0), 8), cv2.GaussianBlur(smooth, (0, 0), 8)
        real = np.clip((np.abs(lo_d - lo_s).max(axis=2) - 12) / 12, 0, 1)[..., None]  # a shape, not haze
        fill = drawn * real + (lo_s + (drawn - lo_d)) * (1 - real)
        out[hole] = fill[hole]
    if tinted_only.any():
        fixed = lab.copy()
        excess = np.clip(((lab[..., 1:] - bg[..., 1:]) @ u), 0, None)
        fixed[..., 1:] -= excess[..., None] * u
        rgb = cv2.cvtColor(np.clip(fixed, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB).astype(np.float32)
        out[tinted_only] = rgb[tinted_only]
    take = hole | tinted_only
    alpha = cv2.GaussianBlur(take.astype(np.float32), (0, 0), 1.2)[..., None]
    result = np.clip(np.rint(f * (1 - alpha) + out * alpha), 0, 255).astype(np.uint8)
    mask = (cv2.dilate(take.astype(np.uint8), K3, iterations=3) > 0).astype(np.uint8) * 255
    return result, mask


LETTER_GROW = 7  # px around the coloured strokes: their white outline and soft glow


def coloured_letters(crop: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray | None:
    """Mask (0/255) of coloured lettering in `box` with its outline, every stroke kept (a lone
    stroke apart from the others too), or None when the box holds no coloured lettering."""
    h, w = crop.shape[:2]
    x0, y0, x1, y1 = box
    inside = np.zeros((h, w), bool)
    inside[max(0, y0) : y1, max(0, x0) : x1] = True
    f = crop.astype(np.float32)
    lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
    chroma = lab[..., 1:] - 128
    strength = np.linalg.norm(chroma, axis=2)
    coloured = inside & (strength > 25)
    if coloured.sum() < MIN_STROKE:
        return None
    u = np.median(chroma[coloured] / strength[coloured][:, None], axis=0)
    u /= max(float(np.linalg.norm(u)), 1e-6)
    key = chroma @ u
    lum = _lum(f)
    letter_dark = (lum < DARK) & (f[..., 2] >= f[..., 1] - 5)
    strong = cv2.morphologyEx((inside & (key > STRONG)).astype(np.uint8), cv2.MORPH_OPEN, K3)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(strong, 8)
    seed = np.zeros((h, w), bool)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] >= MIN_STROKE:
            seed |= labels == i
    if not seed.any():
        return None
    strokes = _grow(seed, inside & ((key > CORE) | letter_dark))
    # Its glow too: any tint of its colour touching the strokes (a halo left behind was painted
    # back into the repair as a blue shadow, 휙).
    halo = _grow(strokes, inside & (key > FAINT))
    return (cv2.dilate(halo.astype(np.uint8), K3, iterations=LETTER_GROW) > 0).astype(np.uint8) * 255


DECOLOUR_REACH = 25  # px around repaired strokes where their colour is taken back out


def decolour_near(image: np.ndarray, strokes: np.ndarray) -> np.ndarray:
    """The strokes' colour taken out around where they were (a redraw that painted a blurred copy,
    a halo LaMa continued): colour (Lab a,b) toward the letters' hue replaced by the picture's own
    around, lightness kept."""
    zone = cv2.dilate((strokes > 0).astype(np.uint8), K3, iterations=DECOLOUR_REACH) > 0
    lab = cv2.cvtColor(image, cv2.COLOR_RGB2LAB).astype(np.float32)
    bg = _smooth_fill(lab, ~zone, (20, 50, 120))
    d = lab[..., 1:] - bg[..., 1:]
    out = lab.copy()
    out[..., 1:][zone] = bg[..., 1:][zone] + np.where(np.abs(d[zone]) < 3, d[zone], 0)
    # Lightness: only right on the strokes' path and only a gentle shade (a shadow of the stroke);
    # the picture's real lines differ much more and stay.
    path = cv2.dilate((strokes > 0).astype(np.uint8), K3, iterations=4) > 0
    ring = (cv2.dilate(path.astype(np.uint8), K3, iterations=12) > 0) & ~path
    near = _smooth_fill(lab[..., :1], ring, (6, 15, 40))[..., 0]
    lo = cv2.GaussianBlur(lab[..., 0], (0, 0), 3)
    dl = lo - near
    gentle = np.clip(1 - (np.abs(dl) - 6) / 8, 0, 1)
    out[..., 0] = np.where(path, lab[..., 0] - dl * gentle, out[..., 0])
    return cv2.cvtColor(np.clip(out, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB)


# -- Neon lettering: a white core in a coloured halo (8화 불끈 over dark cloth and over skin) ------

NEON_CORE = 200  # every channel: the white core
NEON_NEUTRAL = 22  # chroma: the core is near white, not a pale colour
NEON_MIN = 60  # px of a core piece
NEON_NEAR = 32  # px around the cores where the halo is looked for (it reaches farther over dark areas)
NEON_FAR = 45  # px: the background measured beyond this
NEON_CLOSE = 41  # px: notches of the hole narrower than this are filled
NEON_MIN_CORE = 1500  # px of core in all: below, not neon lettering


def neon_cores(crop: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray | None:
    """White letter cores in `box` with a coloured halo around them, or None."""
    h, w = crop.shape[:2]
    x0, y0, x1, y1 = box
    inside = np.zeros((h, w), bool)
    inside[max(0, y0) : y1, max(0, x0) : x1] = True
    f = crop.astype(np.float32)
    lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
    chroma = np.linalg.norm(lab[..., 1:] - 128, axis=2)
    core = inside & (f.min(axis=2) > NEON_CORE) & (chroma < NEON_NEUTRAL)
    core = cv2.morphologyEx(core.astype(np.uint8), cv2.MORPH_OPEN, K3)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(core, 8)
    keep = np.zeros((h, w), bool)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] >= NEON_MIN:
            keep |= labels == i
    if keep.sum() < NEON_MIN_CORE:
        return None
    ring = (cv2.dilate(keep.astype(np.uint8), K3, iterations=8) > 0) & ~keep
    if float(np.median(chroma[ring])) < 12:  # white letters without a coloured glow: not neon
        return None
    return keep


def neon_mask(crop: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray | None:
    """Neon lettering's cores and the halo grown from them (tinted toward the halo's hue or lighter
    than the background), as a 0/255 hole; None when there is none."""
    core = neon_cores(crop, box)
    if core is None:
        return None
    lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
    near = cv2.dilate(core.astype(np.uint8), K3, iterations=NEON_NEAR) > 0
    far = ~(cv2.dilate(core.astype(np.uint8), K3, iterations=NEON_FAR) > 0)
    d = lab - _smooth_fill(lab, far, (15, 40, 100))
    u = np.median(d[near & ~core][:, 1:], axis=0)
    u /= max(float(np.linalg.norm(u)), 1e-6)
    halo = _grow(core, (((d[..., 1:] @ u) > 2) | (d[..., 0] > 4)) & near, 60)
    hole = cv2.dilate(halo.astype(np.uint8), K3, iterations=5)
    # Notches between the halo's lobes still hold some glow (a lighter V between two letters on a
    # dark band, 불끈): closed, the edge runs smooth past them.
    disk = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (NEON_CLOSE, NEON_CLOSE))
    hole = cv2.morphologyEx(hole, cv2.MORPH_CLOSE, disk)
    return (hole > 0).astype(np.uint8) * 255


def neon_erase(crop: np.ndarray, box: tuple[int, int, int, int], lama) -> tuple[np.ndarray, np.ndarray]:
    """(result, mask 0/255) with neon lettering removed by LaMa and a membrane: the fallback when
    the generative model is not there (it redraws cloth folds and skin far better, 불끈 8화)."""
    core = neon_cores(crop, box)
    if core is None:
        raise NoGlow("框里没有找到霓虹发光字")
    f = crop.astype(np.float32)
    lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
    near = cv2.dilate(core.astype(np.uint8), K3, iterations=NEON_NEAR) > 0
    far = ~(cv2.dilate(core.astype(np.uint8), K3, iterations=NEON_FAR) > 0)
    bg = _smooth_fill(lab, far, (15, 40, 100))
    d = lab - bg
    ring = near & ~core
    u = np.median(d[ring][:, 1:], axis=0)
    u /= max(float(np.linalg.norm(u)), 1e-6)
    tint = ((d[..., 1:] @ u) > FAINT) | (d[..., 0] > 6)
    halo = _grow(core, tint & near, 40)
    hole = cv2.dilate(halo.astype(np.uint8), K3, iterations=3) > 0
    rim = (cv2.dilate(hole.astype(np.uint8), K3, iterations=3) > 0) & ~hole
    smooth = membrane(f, hole, rim)
    drawn = _lama_tiled(lama, crop, hole.astype(np.uint8) * 255)
    lo_d, lo_s = cv2.GaussianBlur(drawn, (0, 0), 8), cv2.GaussianBlur(smooth, (0, 0), 8)
    real = np.clip((np.abs(lo_d - lo_s).max(axis=2) - 12) / 12, 0, 1)[..., None]
    fill = drawn * real + (lo_s + (drawn - lo_d)) * (1 - real)
    out = f.copy()
    out[hole] = fill[hole]
    alpha = cv2.GaussianBlur(hole.astype(np.float32), (0, 0), 1.2)[..., None]
    result = np.clip(np.rint(f * (1 - alpha) + out * alpha), 0, 255).astype(np.uint8)
    mask = (cv2.dilate(hole.astype(np.uint8), K3, iterations=3) > 0).astype(np.uint8) * 255
    return result, mask
