"""Turn raw detections into translation units ("regions").

A region is what gets OCR'd, translated and typeset as one piece:
- a speech bubble together with the text detected inside it, or
- a block of free text (narration, captions, SFX) outside any bubble.

Pairing rules:
- each `text_bubble` box joins the bubble that covers most of it (>= `pair_min_cover`);
  several text boxes in one bubble are merged into one text box;
- a `text_free` box mostly inside a bubble is treated as that bubble's text
  (the detector sometimes mislabels text in borderless or glowing bubbles);
- a free-text box that duplicates a bubble-text box is dropped;
- a bubble with no text keeps `text_box=None` (OCR the bubble interior: "……" etc.);
- `text_bubble` with no bubble around it becomes free text: on the sample chapter every such
  case was a stylized SFX the detector mislabeled;
- in a bubble with several text boxes, one whose centre lies outside the bubble's oval (an SFX
  drawn over its corner, like 하아 on a bubble's edge) stays free text of its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from kutoon_engine.detect.regions import Box, Detection, RegionClass, intersection, overlap_small


class RegionKind(StrEnum):
    BUBBLE = "bubble"  # speech bubble (with or without detected text)
    FREE = "free"  # text outside bubbles


@dataclass(frozen=True)
class Region:
    kind: RegionKind
    text_box: Box | None  # None only for a bubble whose text was not detected
    bubble_box: Box | None  # None for free text
    score: float  # best contributing detection score

    @property
    def box(self) -> Box:
        """Outer box: the bubble when there is one, else the text."""
        box = self.bubble_box or self.text_box
        assert box is not None
        return box

    @property
    def missing_text(self) -> bool:
        return self.kind is RegionKind.BUBBLE and self.text_box is None


@dataclass(frozen=True)
class GroupingConfig:
    pair_min_cover: float = 0.5  # share of a text box that must lie inside a bubble to pair them
    duplicate_overlap: float = 0.7  # text_free vs text_bubble overlap that marks a duplicate
    row_tolerance: float = 0.5  # regions whose vertical centers differ by < this x height share a row


def _union(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _cover(inner: Box, outer: Box) -> float:
    inner_area = max(1e-9, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return intersection(inner, outer) / inner_area


def _in_oval(inner: Box, outer: Box) -> bool:
    """Whether a text box's centre lies in the oval inscribed in the bubble's box (a bubble's own
    lines sit around its middle; what is drawn over its corner is not part of it)."""
    rx, ry = max(1e-9, (outer[2] - outer[0]) / 2), max(1e-9, (outer[3] - outer[1]) / 2)
    dx = ((inner[0] + inner[2]) / 2 - (outer[0] + rx)) / rx
    dy = ((inner[1] + inner[3]) / 2 - (outer[1] + ry)) / ry
    return dx * dx + dy * dy <= 1


def reading_order(regions: list[Region], row_tolerance: float = 0.5) -> list[Region]:
    """Top-to-bottom, then left-to-right within a row (webtoon / western order).

    Japanese right-to-left panel order is a later step (design.md §2-①).
    """
    remaining = sorted(regions, key=lambda r: (r.box[1] + r.box[3]) / 2)
    ordered: list[Region] = []
    while remaining:
        head = remaining[0]
        center = (head.box[1] + head.box[3]) / 2
        height = head.box[3] - head.box[1]
        row = [r for r in remaining if abs((r.box[1] + r.box[3]) / 2 - center) < row_tolerance * height]
        row.sort(key=lambda r: r.box[0])
        ordered.extend(row)
        remaining = [r for r in remaining if r not in row]
    return ordered


def group_regions(dets: list[Detection], config: GroupingConfig | None = None) -> list[Region]:
    config = config or GroupingConfig()
    bubbles = [d for d in dets if d.label is RegionClass.BUBBLE]
    texts = [d for d in dets if d.label is RegionClass.TEXT_BUBBLE]
    frees = [d for d in dets if d.label is RegionClass.TEXT_FREE]

    # Free text duplicating bubble text is the same glyphs seen twice: keep the bubble-text copy.
    frees = [f for f in frees if not any(overlap_small(f.box, t.box) >= config.duplicate_overlap for t in texts)]

    members: dict[int, list[Detection]] = {i: [] for i in range(len(bubbles))}
    orphans: list[Detection] = []
    leftover_free: list[Detection] = []

    def best_bubble(det: Detection) -> int | None:
        scored = [(_cover(det.box, b.box), i) for i, b in enumerate(bubbles)]
        cover, index = max(scored, default=(0.0, -1))
        return index if cover >= config.pair_min_cover else None

    for t in texts:
        index = best_bubble(t)
        (members[index] if index is not None else orphans).append(t)
    for f in frees:
        index = best_bubble(f)
        (members[index] if index is not None else leftover_free).append(f)

    regions: list[Region] = []
    for i, bubble in enumerate(bubbles):
        inside = members[i]
        within = [d for d in inside if _in_oval(d.box, bubble.box)]
        if within and len(within) < len(inside):
            leftover_free.extend(d for d in inside if d not in within)
            inside = within
        regions.append(
            Region(
                kind=RegionKind.BUBBLE,
                text_box=_union([d.box for d in inside]) if inside else None,
                bubble_box=bubble.box,
                score=max([bubble.score, *(d.score for d in inside)]),
            )
        )
    regions.extend(Region(RegionKind.FREE, d.box, None, d.score) for d in [*orphans, *leftover_free])
    return reading_order(regions, config.row_tolerance)
