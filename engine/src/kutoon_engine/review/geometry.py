"""Box helpers for review regions (boxes are [x0, y0, x1, y1] lists on the wire)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

import numpy as np

from kutoon_engine.schemas import RegionKind, ReviewRegion

MIN_SIDE = 4.0  # px: smaller boxes are almost certainly a mis-click


def normalize_box(box: Sequence[float], width: float, height: float) -> list[float]:
    """Order corners, clamp to the strip and reject degenerate boxes."""
    x0, y0, x1, y1 = (float(v) for v in box)
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    x0, x1 = max(0.0, x0), min(width, x1)
    y0, y1 = max(0.0, y0), min(height, y1)
    if x1 - x0 < MIN_SIDE or y1 - y0 < MIN_SIDE:
        raise ValueError(f"box too small or outside the strip: {list(box)}")
    return [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]


def quad_bounds(quad: Sequence[Sequence[float]]) -> list[float]:
    xs, ys = [p[0] for p in quad], [p[1] for p in quad]
    return [min(xs), min(ys), max(xs), max(ys)]


def normalize_quad(quad: Sequence[Sequence[float]], width: float, height: float) -> list[list[float]]:
    """Corners clamped to the strip; a quad whose bounds are degenerate is rejected."""
    out = [[round(min(width, max(0.0, float(x))), 1), round(min(height, max(0.0, float(y))), 1)] for x, y in quad]
    x0, y0, x1, y1 = quad_bounds(out)
    if x1 - x0 < MIN_SIDE or y1 - y0 < MIN_SIDE:
        raise ValueError(f"quad too small or outside the strip: {list(quad)}")
    return out


def map_quad(quad: Sequence[Sequence[float]], old: Sequence[float], new: Sequence[float]) -> list[list[float]]:
    """The quad carried along when its bounding box is moved or resized from `old` to `new`."""
    sx = (new[2] - new[0]) / max(1e-6, old[2] - old[0])
    sy = (new[3] - new[1]) / max(1e-6, old[3] - old[1])
    return [[round(new[0] + (x - old[0]) * sx, 1), round(new[1] + (y - old[1]) * sy, 1)] for x, y in quad]


def quad_frame(quad: Sequence[Sequence[float]]) -> tuple[float, float, float, float, float]:
    """(centre x, centre y, width, height, angle in radians clockwise): the upright rectangle a
    quad straightens to, sides the mean of its opposite edges, turned like its top and bottom."""
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = quad
    w = (math.hypot(bx - ax, by - ay) + math.hypot(cx - dx, cy - dy)) / 2
    h = (math.hypot(dx - ax, dy - ay) + math.hypot(cx - bx, cy - by)) / 2
    angle = math.atan2((by - ay) + (cy - dy), (bx - ax) + (cx - dx))
    return (ax + bx + cx + dx) / 4, (ay + by + cy + dy) / 4, max(w, 1.0), max(h, 1.0), angle


def homography(src: Sequence[Sequence[float]], dst: Sequence[Sequence[float]]) -> np.ndarray:
    """The 3×3 projective map taking the four `src` points to the four `dst` points."""
    rows, rhs = [], []
    for (x, y), (u, v) in zip(src, dst, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        rhs += [u, v]
    h = np.linalg.solve(np.array(rows, float), np.array(rhs, float))
    return np.append(h, 1.0).reshape(3, 3)


def apply_homography(h: np.ndarray, points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
    out = []
    for x, y in points:
        u, v, w = h @ np.array([x, y, 1.0])
        out.append((u / w, v / w))
    return out


def rect_corners(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def outer_key(region: ReviewRegion) -> str:
    """The field holding the box a region is drawn by (`outer_box`), which its quad belongs to."""
    return "bubble_box" if region.kind is RegionKind.BUBBLE and region.bubble_box else "text_box"


def outer_box(region: ReviewRegion) -> list[float]:
    box = region.bubble_box if region.kind is RegionKind.BUBBLE and region.bubble_box else region.text_box
    box = box or region.bubble_box
    assert box is not None, f"region {region.id} has no box"
    return box


def reading_order[T](
    items: list[T], box_of: Callable[[T], Sequence[float]], row_tolerance: float = 0.5, rtl: bool = False
) -> list[T]:
    """Top-to-bottom; items whose centers are within `row_tolerance` x height share a row, read
    left-to-right (webtoons) or right-to-left (`rtl`: Japanese manga)."""

    def center(item: T) -> float:
        b = box_of(item)
        return (b[1] + b[3]) / 2

    remaining = sorted(items, key=center)
    ordered: list[T] = []
    while remaining:
        head = remaining[0]
        b = box_of(head)
        limit = row_tolerance * (b[3] - b[1])
        row = [r for r in remaining if abs(center(r) - center(head)) < limit] or [head]
        row.sort(key=(lambda r: -box_of(r)[2]) if rtl else (lambda r: box_of(r)[0]))
        ordered.extend(row)
        ids = {id(r) for r in row}
        remaining = [r for r in remaining if id(r) not in ids]
    return ordered
