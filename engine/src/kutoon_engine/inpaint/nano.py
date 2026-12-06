"""Text removal by the image model (Nano Banana 2) for regions a person chose it for.

The automatic cascade handles most lettering; for the hard cases (translucent letters over hair,
motion-blurred strokes over a rainy sky) the user found Nano Banana far better (14/17.webp,
2026-11-09) and wants to pick it per region. The model returns the whole window redrawn at its own
size and slightly recoloured: it is resized back, aligned, colour-matched to the original around
the region, and only the region's box (grown, feathered) is taken from it.
"""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from kutoon_engine.inpaint import generative as G

CONTEXT = 0.35  # window margin around the box, as a share of its long side
MIN_MARGIN = 96
GROW = 10  # px around the box taken from the redraw
FEATHER = 6.0
PAPER = 250  # every channel at least this once the letters are closed away: blank paper (a gutter)
PAPER_CLOSE = 25  # px: wider than the letters' strokes and outlines
PAPER_MIN = 2000  # px: a paper area this large, not a highlight
# Share of it already white before closing: a gutter ≈ 1.0; a white ship hull crossed by black
# letters, joined to the page margin (作品W2 1화 촤아아) 0.79; bright skin under fine hair 0.12.
PAPER_BARE = 0.9
PAPER_INK = 80  # grey level: darker is lettering or line work, not artwork's fill
PAPER_ART = 15  # px: a solid area at least this wide is artwork (letter strokes and edges are thinner)
PAPER_REACH = 12  # px kept off paper around artwork
PAPER_LOCAL = 31  # px: the neighbourhood that must be bare white for a lettered place to be paper


def paper(crop: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(mask, colour) of blank paper with the letters on it closed away. The model fills a white
    gutter between panels with an invented continuation of the picture (作品W2 1화: a faded copy
    of the face above the panel); paper stays paper. Mostly bare white before closing: bright skin
    crossed by fine hair closes to white too but is not paper."""
    closed = cv2.morphologyEx(crop, cv2.MORPH_CLOSE, np.ones((PAPER_CLOSE, PAPER_CLOSE), np.uint8))
    flat = (closed.min(axis=2) >= PAPER).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(flat, connectivity=4)
    bare = crop.min(axis=2) >= PAPER
    big = np.zeros(flat.shape, bool)
    for i in range(1, count):
        part = labels == i
        if stats[i, cv2.CC_STAT_AREA] >= PAPER_MIN and bare[part].mean() >= PAPER_BARE:
            big |= part
    # Letters with a white outline next to a white gutter close into it (作品W2 4화 씨익 over a
    # shirt by the panel edge, 2026-11-11): the shirt under them was painted white. Paper is never
    # next to artwork: places near a solid area of colour or mid tone are left to the redraw.
    grey = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    art = ((crop.min(axis=2) < PAPER - 15) & (grey > PAPER_INK)).astype(np.uint8)
    art = cv2.morphologyEx(art, cv2.MORPH_OPEN, np.ones((PAPER_ART, PAPER_ART), np.uint8))
    big &= ~(cv2.dilate(art, np.ones((3, 3), np.uint8), iterations=PAPER_REACH) > 0)
    # And each place must be white around it, the letters left aside: a light grey wall next to
    # the gutter closes to white with it but is not paper (씨익 painted thickly, 2026-11-11).
    unlettered = (grey >= PAPER_INK).astype(np.float32)
    around = cv2.blur((bare & (grey >= PAPER_INK)).astype(np.float32), (PAPER_LOCAL, PAPER_LOCAL))
    share = around / np.maximum(cv2.blur(unlettered, (PAPER_LOCAL, PAPER_LOCAL)), 1e-6)
    big &= bare | (share >= PAPER_BARE)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(big.astype(np.uint8), connectivity=4)
    for i in range(1, count):  # what is left between letters and artwork: scraps, not paper
        if stats[i, cv2.CC_STAT_AREA] < PAPER_MIN or bare[labels == i].mean() < PAPER_BARE:
            big[labels == i] = False
    return big, closed


CHANGED_DIFF = 40  # colour distance: the redraw changed the picture there (the letters)
CHANGED_GROW = 5  # px kept around it (soft letter edges)
LOCAL_SIGMA = 30.0  # px: how far a colour correction reaches
LOCAL_AGREE = 30  # colour distance: original and redraw agree there (a moved line does not count)


def match_local(original: np.ndarray, drawn: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """The redraw shifted towards the original's colours around the hole, place by place: one
    offset for a hole spanning a white bubble and dark art turned the bubble grey (촤아아 painted
    with its bubbles, 2026-11-11). Where nothing to compare is near, the overall offset."""
    keep = ~(cv2.dilate(hole.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=3) > 0)
    delta = original.astype(np.float32) - drawn.astype(np.float32)
    valid = keep & (np.abs(delta).max(axis=2) < LOCAL_AGREE)
    if valid.sum() < 50:
        return G.match_colours(original, drawn, hole)
    overall = np.median(delta[valid], axis=0)
    weight = cv2.GaussianBlur(valid.astype(np.float32), (0, 0), LOCAL_SIGMA)
    out = drawn.astype(np.float32)
    for c in range(3):
        field = cv2.GaussianBlur(np.where(valid, delta[..., c], 0).astype(np.float32), (0, 0), LOCAL_SIGMA)
        local = np.where(weight > 0.02, field / np.maximum(weight, 1e-6), overall[c])
        out[..., c] += local
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def window(shape: tuple[int, int], box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    h, w = shape
    x0, y0, x1, y1 = box
    m = max(MIN_MARGIN, int(max(x1 - x0, y1 - y0) * CONTEXT))
    return max(0, x0 - m), max(0, y0 - m), min(w, x1 + m), min(h, y1 + m)


def nano_erase(
    crop: np.ndarray,
    box: tuple[int, int, int, int],
    client,
    prompt: str | None = None,
    area: np.ndarray | None = None,
    changed_only: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """(patched crop, mask of the pixels taken) with the text in `box` (crop px) removed. `area`
    (crop-sized, non-zero = take): the pixels to take from the redraw instead of the grown box (a
    painted area: nothing else of the redraw reaches the page). `changed_only`: inside it, only where
    the redraw clearly differs from the original (the letters, a little around): elsewhere the
    original is exact, and a rough paint edge crossing a face no longer shows the model's own
    version of its lines (쾅탕탕탕, 2026-11-11)."""
    h, w = crop.shape[:2]
    image = Image.fromarray(crop)
    answer = client.erase_text(image, prompt=prompt) if prompt else client.erase_text(image)
    drawn = np.asarray(answer.resize((w, h), Image.Resampling.LANCZOS))
    x0, y0, x1, y1 = box
    if area is None:
        area = np.zeros((h, w), np.uint8)
        area[max(0, y0 - GROW) : min(h, y1 + GROW), max(0, x0 - GROW) : min(w, x1 + GROW)] = 1
    else:
        area = (area > 0).astype(np.uint8)
    drawn = G.align(crop, drawn, (area > 0) | paper(crop)[0])  # aligned on the artwork, not the blank
    drawn = match_local(crop, drawn, area > 0)
    whole = area  # what replaces the page: the original where the redraw is not taken
    if changed_only:
        diff = np.abs(crop.astype(np.int16) - drawn.astype(np.int16)).max(axis=2) > CHANGED_DIFF
        diff = cv2.morphologyEx(diff.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))  # specks
        grown = cv2.dilate(diff, np.ones((3, 3), np.uint8), iterations=CHANGED_GROW)
        area = (area & grown).astype(np.uint8)
    alpha = np.clip(cv2.GaussianBlur(area.astype(np.float32), (0, 0), FEATHER) * 1.6, 0, 1)
    alpha = np.maximum(alpha, area.astype(np.float32) * (cv2.erode(area, np.ones((3, 3), np.uint8), iterations=8) > 0))
    blank, colour = paper(crop)
    drawn = drawn.copy()
    drawn[blank] = colour[blank]
    mixed = crop.astype(np.float32) * (1 - alpha[..., None]) + drawn.astype(np.float32) * alpha[..., None]
    taken = (alpha > 0.01).astype(np.uint8) * 255
    if changed_only:
        around = cv2.GaussianBlur(whole.astype(np.float32), (0, 0), FEATHER) > 0.01
        taken = np.maximum(taken, around.astype(np.uint8) * 255)
    return np.clip(np.rint(mixed), 0, 255).astype(np.uint8), taken
