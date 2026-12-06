"""Poisson seam hiding (`inpaint.blend`)."""

from __future__ import annotations

import numpy as np

from kutoon_engine.inpaint.blend import seamless


def _gradient(h: int = 160, w: int = 200) -> np.ndarray:
    x = np.linspace(80, 200, w, dtype=np.float32)
    return np.repeat(np.repeat(x[None, :, None], h, axis=0), 3, axis=2)


def test_a_colour_drift_is_removed_and_the_texture_kept():
    original = _gradient()
    rng = np.random.default_rng(0)
    grain = rng.normal(0, 6, original.shape[:2]).astype(np.float32)[..., None]
    repaired = np.clip(original + 30 + grain, 0, 255).astype(np.uint8)  # 30 levels too bright, grainy
    hole = np.zeros(original.shape[:2], bool)
    hole[50:110, 60:140] = True
    out = seamless(original.astype(np.uint8), repaired, hole).astype(np.float32)
    inside = out[hole] - original[hole]
    assert abs(float(inside.mean())) < 4, "the drift is gone"
    assert float((out[hole] - (original[hole] + grain[hole])).std()) < 4, "the grain survives"
    assert (out[~hole] == original.astype(np.uint8)[~hole]).all(), "nothing outside the hole moves"


def test_a_drift_that_varies_across_the_hole_follows_its_edges():
    original = _gradient()
    drift = np.linspace(-25, 25, original.shape[1], dtype=np.float32)[None, :, None]
    repaired = np.clip(original + drift, 0, 255).astype(np.uint8)
    hole = np.zeros(original.shape[:2], bool)
    hole[40:120, 30:170] = True
    out = seamless(original.astype(np.uint8), repaired, hole).astype(np.float32)
    assert float(np.abs(out[hole] - original[hole]).mean()) < 4
