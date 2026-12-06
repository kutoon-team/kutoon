"""Gradient-domain (Poisson) seam hiding for inpainted patches.

A repair (LaMa, the generative redraw) keeps its texture but drifts in colour and light: a patch
a shade off its surroundings shows as a block on a gradient bubble or a tinted background. The
fix (Pérez et al. 2003, as PhotoCraft's `membrane_fill` does it, Apache-2.0/MIT, ideas only) is
f = g + h: the repair g plus a smooth membrane h that carries the colour mismatch at the hole's
edge, interpolated harmonically (Laplace's equation) across the hole. The texture stays; the
seam goes.

The mismatch is measured on a ring just outside the hole, where the repair model also predicted
the picture (LaMa and the redraw paint the whole crop): blurred first, so only the colour drift
moves the membrane, not the model's softer detail.
"""

from __future__ import annotations

import cv2
import numpy as np

GAP = 6  # px left between the hole and the measuring band: the letters' fringe and glow live there
RING = 6  # px wide band where the mismatch is measured
DRIFT_SIGMA = 4.0  # blur of the mismatch: colour drift only
OUTLIER = 12.0  # grey levels from the band's median: leftover lettering, not drift
COARSE_SIDE = 96  # the membrane is solved at this size first (it is smooth), then refined
COARSE_ITERATIONS = 400
FINE_ITERATIONS = 60
MAX_SHIFT = 60.0  # grey levels: a larger mismatch is a different picture, not a drift


def _relax(h: np.ndarray, hole: np.ndarray, iterations: int) -> np.ndarray:
    """Jacobi steps of Laplace's equation inside `hole`; the other pixels are fixed boundary."""
    kernel = np.array([[0, 0.25, 0], [0.25, 0, 0.25], [0, 0.25, 0]], np.float32)
    for _ in range(iterations):
        avg = cv2.filter2D(h, -1, kernel, borderType=cv2.BORDER_REPLICATE)
        h = np.where(hole[..., None], avg, h)
    return h


def membrane(mismatch: np.ndarray, hole: np.ndarray, ring: np.ndarray) -> np.ndarray:
    """Harmonic interpolation into `hole` of `mismatch` (H×W×C float) known on `ring`."""
    known = ring.astype(np.float32)
    h, w = hole.shape
    # Start from a coarse solution: Jacobi alone would need thousands of steps on a big hole.
    scale = min(1.0, COARSE_SIDE / max(h, w))
    small = (max(4, round(w * scale)), max(4, round(h * scale)))
    weight = cv2.resize(known, small, interpolation=cv2.INTER_AREA)
    vals = cv2.resize(mismatch * known[..., None], small, interpolation=cv2.INTER_AREA)
    have = weight > 1e-3
    coarse = np.zeros_like(vals)
    coarse[have] = vals[have] / weight[have][..., None]
    free = ~have
    coarse[free] = vals[have].mean(axis=0) / max(float(weight[have].mean()), 1e-3) if have.any() else 0
    coarse = _relax(coarse, free, COARSE_ITERATIONS)
    up = cv2.resize(coarse, (w, h), interpolation=cv2.INTER_LINEAR)
    field = np.where(ring[..., None], mismatch, up)
    return _relax(field, hole, FINE_ITERATIONS)


def _band(original: np.ndarray, repaired: np.ndarray, hole: np.ndarray):
    """(domain, band, mismatch): the membrane is solved over the hole and the gap around it, from
    the mismatch measured on a band GAP px away. A ring hugging a letter-shaped hole holds the
    letters' anti-aliased fringe and glow: read as drift, it printed the letters back into the
    fill (white bubbles, 98, 할짝 on the regression set, 2026-11-09). Outliers are dropped too."""
    kernel = np.ones((3, 3), np.uint8)
    domain = cv2.dilate(hole.astype(np.uint8), kernel, iterations=GAP) > 0
    band = (cv2.dilate(domain.astype(np.uint8), kernel, iterations=RING) > 0) & ~domain
    raw = original.astype(np.float32) - repaired.astype(np.float32)
    mismatch = np.clip(cv2.GaussianBlur(raw, (0, 0), DRIFT_SIGMA), -MAX_SHIFT, MAX_SHIFT)
    # A drift varies slowly; a pixel far off the smoothed mismatch is something else (a glow).
    # (Compared after a light blur: fine texture — rain streaks, screentone — differs pixel by pixel
    # between the model's picture and the original and would reject the whole band.)
    near = cv2.GaussianBlur(raw, (0, 0), 1.5)
    band &= np.abs(near - mismatch).max(axis=2) <= OUTLIER
    return domain, band, mismatch


def corrected(original: np.ndarray, repaired: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """`repaired` with the membrane added around `hole` (the hole, its ring and the box around
    them); elsewhere as it was. For callers that paste with their own feathered edge."""
    hole = hole > 0
    out = repaired.copy()
    if not hole.any():
        return out
    domain, ring, mismatch = _band(original, repaired, hole)
    if ring.sum() < 8:
        return out
    grown = domain | ring
    ys, xs = np.nonzero(grown)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    field = membrane(mismatch[y0:y1, x0:x1], domain[y0:y1, x0:x1], ring[y0:y1, x0:x1])
    out[y0:y1, x0:x1] = np.clip(np.rint(repaired[y0:y1, x0:x1].astype(np.float32) + field), 0, 255).astype(np.uint8)
    return out


def seamless(original: np.ndarray, repaired: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """`repaired` (a full prediction of the crop) with its colour pulled to `original` around
    `hole`; only the hole's pixels change. Returns uint8 RGB."""
    hole = hole > 0
    if not hole.any():
        return original.copy()
    domain, ring, mismatch = _band(original, repaired, hole)
    if ring.sum() < 8:
        return np.where(hole[..., None], repaired, original)
    grown = domain | ring
    # Solve on the hole's bounding box (plus the ring) only.
    ys, xs = np.nonzero(grown)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    field = membrane(mismatch[y0:y1, x0:x1], domain[y0:y1, x0:x1], ring[y0:y1, x0:x1])
    out = original.copy()
    fixed = repaired[y0:y1, x0:x1].astype(np.float32) + field
    region = out[y0:y1, x0:x1]
    sel = hole[y0:y1, x0:x1]
    region[sel] = np.clip(np.rint(fixed[sel]), 0, 255).astype(np.uint8)
    return out


HARMONIZE_SIGMA = 6.0  # px: what counts as "colour" (low frequency) against "detail"


def harmonize(original: np.ndarray, repaired: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """Frequency separation (PhotoCraft's retouching idea): inside `hole`, the repair's detail
    (high frequency: rain streaks, grain) on the colour of the original's surroundings carried
    smoothly across the hole (low frequency, harmonic interpolation). For a fill whose middle
    drifts while its edge matches — Poisson cannot see that, LaMa's warm tint inside a grey sky
    (16.webp, 2026-11-09). Returns uint8 RGB, the hole changed only."""
    hole = hole > 0
    if not hole.any():
        return original.copy()
    kernel = np.ones((3, 3), np.uint8)
    grown = cv2.dilate(hole.astype(np.uint8), kernel, iterations=RING + 2) > 0
    ring = grown & ~hole
    if ring.sum() < 8:
        return np.where(hole[..., None], repaired, original)
    rep = repaired.astype(np.float32)
    detail = rep - cv2.GaussianBlur(rep, (0, 0), HARMONIZE_SIGMA)
    low = cv2.GaussianBlur(original.astype(np.float32), (0, 0), 1.0)
    ys, xs = np.nonzero(grown)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    colour = membrane(low[y0:y1, x0:x1], hole[y0:y1, x0:x1], ring[y0:y1, x0:x1])
    out = original.copy()
    region = out[y0:y1, x0:x1]
    sel = hole[y0:y1, x0:x1]
    region[sel] = np.clip(np.rint(colour[sel] + detail[y0:y1, x0:x1][sel]), 0, 255).astype(np.uint8)
    return out
