"""Lettering in a turned or distorted box (`ReviewRegion.quad`).

The text is fitted in the upright rectangle the quad straightens to (same centre, sides the mean of
its opposite edges), exactly as in any box, then drawn through the projective map taking that
rectangle onto the quad: turned, slanted or in perspective like the lettering it replaces.
"""

from __future__ import annotations

import math

import numpy as np

from kutoon_engine.review.geometry import apply_homography, homography, outer_key, quad_bounds, quad_frame, rect_corners
from kutoon_engine.schemas import ReviewRegion


def upright(region: ReviewRegion) -> list[float]:
    """The rectangle the region's quad straightens to."""
    assert region.quad is not None
    cx, cy, w, h, _ = quad_frame(region.quad)
    return [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]


def warp_of(region: ReviewRegion) -> np.ndarray:
    """The map from the upright rectangle onto the quad."""
    assert region.quad is not None
    return homography(rect_corners(*upright(region)), region.quad)


def frame_angle(region: ReviewRegion) -> float:
    """Degrees (clockwise) the region's box is turned; 0 for an upright box."""
    return math.degrees(quad_frame(region.quad)[4]) if region.quad is not None else 0.0


def straightened(region: ReviewRegion) -> ReviewRegion:
    """The region as if its box were the upright rectangle: what the typesetter fits the text in.
    A bubble's text box follows into the same frame; an SFX is set level (the warp turns it)."""
    assert region.quad is not None
    rect = upright(region)
    key = outer_key(region)
    update: dict = {key: rect, "quad": None}
    if key == "bubble_box" and region.text_box is not None:
        back = np.linalg.inv(warp_of(region))
        x0, y0, x1, y1 = quad_bounds(apply_homography(back, rect_corners(*region.text_box)))
        inner = [max(rect[0], x0), max(rect[1], y0), min(rect[2], x1), min(rect[3], y1)]
        update["text_box"] = inner if inner[2] - inner[0] > 1 and inner[3] - inner[1] > 1 else None
    if region.kind.value == "sfx" and not (region.typeset and region.typeset.direction):
        update["sfx_direction"] = "horizontal"
    return region.model_copy(update=update)
