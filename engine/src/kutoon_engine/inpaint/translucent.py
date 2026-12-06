"""Translucent letters: a grey letter face laid semi-transparently over the artwork, with an opaque
dark outline (作品W2 1화 #7 / Desktop 14.webp: big SFX over hair, a face and machinery).

Repairing such letters (LaMa, a redraw) invents the picture under them and smears hair and
machinery. But the picture is still there, only blended with the letter's grey: observed =
k·picture + b. Unblending, picture = (observed − b)/k, brings the real artwork back (PhotoCraft's
"Color to Alpha" idea, Apache-2.0/MIT, ideas only). The outline is opaque and is repaired instead.

Works on what a person painted roughly over the letters (`paint`), so it does not need to find
letters on its own:

* letter face: grey (low chroma) pixels lifted out of their surroundings once fine lines drawn on
  top are closed away, plus every grey pixel of the same tone (over a bright face the grey face is
  darker than what surrounds it);
* outline: dark pixels in a band hugging the face;
* k and b per channel per tile (spread and median of the face against the picture just outside the
  letters), smoothed across the image; lines drawn on top of the letters (dark) are left as they are;
* an unblended colour outside the range of the picture nearby is not trusted: repaired instead.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

CHROMA = 22  # Lab |a|+|b| below this: grey
LIFT = 5  # grey levels above the local median (after closing) for a sure face pixel
TONE = 26  # grey levels from the face's tone for the other face pixels
OUTLINE_DARK = 100
OUTLINE_BAND = 8
TILE = 140
K_RANGE = (0.15, 0.9)
MARGIN = 18.0  # grey levels outside the nearby picture's range: an unblended colour not trusted
MIN_FACE_SHARE = 0.2  # share of the paint that must be letter face for the mode to apply
MIN_OUTLINE_SHARE = 0.03
FACE_REACH = 15  # px from an outline
FACE_NEAR = 0.65  # share of the face that close: 14.webp 0.77; a sky by black strokes ≤ 0.53


@dataclass
class Separation:
    unblended: np.ndarray  # RGB uint8: the crop with the letter face unblended
    repair: np.ndarray  # bool: pixels to repair (outline, its soft edge, untrusted face)
    letters: np.ndarray  # bool: face | outline


def _letter_parts(image: np.ndarray, paint: np.ndarray):
    grey = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    lab = cv2.cvtColor(image, cv2.COLOR_RGB2LAB).astype(np.float32)
    chroma = np.abs(lab[..., 1] - 128) + np.abs(lab[..., 2] - 128)
    closed = cv2.morphologyEx(grey, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))  # lines on top closed away
    lift = closed.astype(np.int16) - cv2.medianBlur(closed, 61).astype(np.int16)
    sure = (lift > LIFT) & (chroma < CHROMA) & (closed > 100) & paint
    tone = float(np.median(closed[sure])) if sure.any() else None
    face = sure
    if tone is not None:
        face = (sure | ((np.abs(closed.astype(np.float32) - tone) < TONE) & (chroma < CHROMA))) & paint
    face = cv2.morphologyEx(face.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    face = cv2.morphologyEx(face, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)) > 0
    band = (cv2.dilate(face.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=OUTLINE_BAND) > 0) & ~face
    outline = band & (grey < OUTLINE_DARK) & paint
    outline = (cv2.dilate(outline.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0) & ~face
    return grey, face, outline


def looks_translucent(image: np.ndarray, paint: np.ndarray) -> bool:
    """The painted letters are translucent grey with a dark outline (not solid ink)."""
    paint = paint > 0
    if paint.sum() < 200:
        return False
    _grey, face, outline = _letter_parts(image, paint)
    area = float(paint.sum())
    if face.sum() / area < MIN_FACE_SHARE or outline.sum() / area < MIN_OUTLINE_SHARE:
        return False
    # A letter face lies between its outlines: most of it close to one. A grey sky painted around
    # solid black strokes is "grey with a dark edge" too, but mostly far from them (16/17.webp).
    distance = cv2.distanceTransform((~outline).astype(np.uint8), cv2.DIST_L2, 3)
    return float((distance[face] < FACE_REACH).mean()) >= FACE_NEAR


def separate(image: np.ndarray, paint: np.ndarray) -> Separation:
    """Unblend the translucent letter face under `paint`; report what still needs a repair."""
    paint = paint > 0
    grey, face, outline = _letter_parts(image, paint)
    f = image.astype(np.float32)
    h, w = grey.shape
    letters = face | outline
    near = (cv2.dilate(letters.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=30) > 0) & ~letters
    # Face pixels not covered by lines drawn on top of the letters (those are darker).
    blended = face & (grey.astype(np.int16) > cv2.medianBlur(grey, 9).astype(np.int16) - 25)

    kmap = np.zeros((h, w, 3), np.float32)
    bmap = np.zeros((h, w, 3), np.float32)
    lo = np.zeros((h, w, 3), np.float32)
    hi = np.zeros((h, w, 3), np.float32)
    weight = np.zeros((h, w), np.float32)
    rweight = np.zeros((h, w), np.float32)
    step = TILE // 2
    for y in range(0, h, step):
        for x in range(0, w, step):
            tile = (slice(y, min(h, y + TILE)), slice(x, min(w, x + TILE)))
            a, b = blended[tile], near[tile]
            if b.sum() >= 200:
                q = np.percentile(f[tile][b], [3, 97], axis=0)
                lo[tile] += q[0]
                hi[tile] += q[1]
                rweight[tile] += 1
            if a.sum() < 150 or b.sum() < 300:
                continue
            inside, outside = f[tile][a], f[tile][b]
            qi = np.percentile(inside, [10, 90], axis=0)
            qo = np.percentile(outside, [10, 90], axis=0)
            k = np.clip((qi[1] - qi[0]) / np.maximum(qo[1] - qo[0], 1), *K_RANGE)
            kmap[tile] += k
            bmap[tile] += np.median(inside, axis=0) - k * np.median(outside, axis=0)
            weight[tile] += 1
    have = weight > 0
    out = f.copy()
    repair = outline.copy()
    if have.any():
        kmap[have] /= weight[have][:, None]
        bmap[have] /= weight[have][:, None]
        for field in (kmap, bmap):
            for c in range(3):
                channel = field[..., c]
                channel[~have] = channel[have].mean()
                field[..., c] = cv2.GaussianBlur(channel, (0, 0), 25)
        out[blended] = (f[blended] - bmap[blended]) / kmap[blended]
        known = rweight > 0
        lo[known] /= rweight[known][:, None]
        hi[known] /= rweight[known][:, None]
        wrong = blended & known & ((out < lo - MARGIN) | (out > hi + MARGIN)).any(axis=2)
        wrong = (cv2.dilate(wrong.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & face
        repair |= wrong
    else:  # nothing to estimate from: the whole face is repaired
        repair |= face
    # The outline's soft edge (and the face's anti-aliased rim) goes with it.
    repair = (cv2.dilate(repair.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0) & paint
    repair |= outline
    return Separation(np.clip(np.rint(out), 0, 255).astype(np.uint8), repair, letters)
