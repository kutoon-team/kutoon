"""Box helpers for review regions (boxes are [x0, y0, x1, y1] lists on the wire)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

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
