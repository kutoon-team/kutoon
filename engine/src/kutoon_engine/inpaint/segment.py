"""Pixel text masks from a segmentation model (comic-text-mask, MIT, 2026-11-06).

The hand-made lettering masks (`masks.lettering_mask_info`) guess the letters from colour and
outline, and over-reach on gradient letters with glows, titles and lettering over busy art (they
fall back to most of the box). The model marks the strokes themselves, glows included. It misses
some styles completely (dark red on dark, light gold on cream, outline-only letters), so it is used
only when it finds a plausible amount of text and the hand-made mask over-reaches (see `choose`).
"""

from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

MODEL = "comic-text-mask"
SIZE = 384  # the model's square input (letterboxed, zero padding)
THRESHOLD = 0.5
#: The model's text must cover at least this share of the box: less means it missed the letters.
MIN_SHARE = 0.12
#: The hand-made mask is distrusted above this share of the box (it fell back to most of the box).
OVERREACH = 0.7


class TextSegmenter:
    """TorchScript model, normalisation built in; one inference at a time."""

    def __init__(self, model_path: Path) -> None:
        import torch

        self._torch = torch
        self._net = torch.jit.load(str(model_path), map_location="cpu").eval()
        self._lock = threading.Lock()

    def probability(self, patch: np.ndarray) -> np.ndarray:
        """Text probability (0–1) for every pixel of an RGB uint8 patch."""
        h, w = patch.shape[:2]
        scale = SIZE / max(h, w)
        nh, nw = max(1, round(h * scale)), max(1, round(w * scale))
        square = np.zeros((SIZE, SIZE, 3), np.uint8)
        square[:nh, :nw] = cv2.resize(patch, (nw, nh), interpolation=cv2.INTER_AREA)
        x = self._torch.from_numpy(square).permute(2, 0, 1)[None]
        with self._lock, self._torch.no_grad():
            prob = self._net(x)[0, 0].numpy()
        return cv2.resize(prob[:nh, :nw], (w, h), interpolation=cv2.INTER_LINEAR)

    def mask(self, image: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
        """0/255 mask over `image`: the text the model finds in the box (grown 8%, like a
        detector crop), slightly grown to cover the strokes' soft edges."""
        x0, y0, x1, y1 = box
        g = round(max(x1 - x0, y1 - y0) * 0.08)
        sx0, sy0 = max(0, x0 - g), max(0, y0 - g)
        sx1, sy1 = min(image.shape[1], x1 + g), min(image.shape[0], y1 + g)
        out = np.zeros(image.shape[:2], np.uint8)
        if sx1 - sx0 < 4 or sy1 - sy0 < 4:
            return out
        text = (self.probability(image[sy0:sy1, sx0:sx1]) > THRESHOLD).astype(np.uint8)
        grow = max(2, round(min(x1 - x0, y1 - y0) * 0.015))
        text = cv2.dilate(text, np.ones((3, 3), np.uint8), iterations=grow)
        out[sy0:sy1, sx0:sx1] = text * 255
        return out


def choose(
    image_shape: tuple[int, int],
    box: tuple[int, int, int, int],
    hand: np.ndarray | None,
    mode: str,
    model: np.ndarray | None,
) -> tuple[np.ndarray | None, str]:
    """The mask to erase with: the model's when it found enough text and the hand-made one over-
    reaches (or only went by colour); else the hand-made one. Returns (mask, mode); "seg" for the model."""
    if model is None:
        return hand, mode
    x0, y0, x1, y1 = box
    area = max(1, (x1 - x0) * (y1 - y0))
    found = float((model[y0:y1, x0:x1] > 0).sum()) / area
    if found < MIN_SHARE:
        return hand, mode
    reach = 1.0 if hand is None else float((hand[y0:y1, x0:x1] > 0).sum()) / area
    if reach >= OVERREACH or mode == "strokes" or hand is None:
        return model, "seg"
    return hand, mode
