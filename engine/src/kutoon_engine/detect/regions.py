"""Detection primitives and box geometry."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import IntEnum

Box = tuple[float, float, float, float]  # x0, y0, x1, y1 (end-exclusive), strip pixels


class RegionClass(IntEnum):
    """Class ids of ogkalu/comic-text-and-bubble-detector."""

    BUBBLE = 0
    TEXT_BUBBLE = 1  # text inside a speech bubble
    TEXT_FREE = 2  # text outside bubbles: narration, captions, SFX


@dataclass(frozen=True)
class Detection:
    label: RegionClass
    score: float
    box: Box

    def shifted(self, dx: float = 0.0, dy: float = 0.0) -> Detection:
        x0, y0, x1, y1 = self.box
        return replace(self, box=(x0 + dx, y0 + dy, x1 + dx, y1 + dy))

    @property
    def area(self) -> float:
        return area(self.box)


def area(box: Box) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def intersection(a: Box, b: Box) -> float:
    return area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def iou(a: Box, b: Box) -> float:
    inter = intersection(a, b)
    union = area(a) + area(b) - inter
    return inter / union if union > 0 else 0.0


def overlap_small(a: Box, b: Box) -> float:
    """Intersection over the smaller box: 1.0 when one box contains the other."""
    smaller = min(area(a), area(b))
    return intersection(a, b) / smaller if smaller > 0 else 0.0
