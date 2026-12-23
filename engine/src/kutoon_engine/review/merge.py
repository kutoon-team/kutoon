"""Merge a fresh detection run into a chapter that may already have been reviewed.

Kept as is: manual regions, auto regions the user edited (or set the glyphs of), and confirmed regions
(finishing a chapter review confirms every region in it).
Replaced: pending, unedited auto regions (they are the previous run's output).
A new detection is skipped when it overlaps a kept region or a suppressed
(user-deleted) box, so human decisions always win.
"""

from __future__ import annotations

import uuid

from kutoon_engine.detect.grouping import Region
from kutoon_engine.detect.grouping import RegionKind as GroupKind
from kutoon_engine.detect.regions import iou, overlap_small
from kutoon_engine.review.geometry import outer_box, reading_order
from kutoon_engine.schemas import (
    ChapterRegions,
    DetectionInfo,
    RegionKind,
    RegionOrigin,
    ReviewRegion,
    ReviewState,
)

KEEP_IOU = 0.5
KEEP_CONTAIN = 0.8
SUPPRESS_IOU = 0.5


def _is_human(region: ReviewRegion) -> bool:
    # Glyphs a person set (in the review, before any OCR) are a decision too.
    return (
        region.origin is RegionOrigin.MANUAL
        or region.edited
        or region.glyphs_edited
        or region.review is ReviewState.CONFIRMED
    )


def to_review_region(region: Region) -> ReviewRegion:
    def box(b: tuple[float, float, float, float] | None) -> list[float] | None:
        return None if b is None else [round(v, 1) for v in b]

    return ReviewRegion(
        id=uuid.uuid4().hex[:12],
        kind=RegionKind.BUBBLE if region.kind is GroupKind.BUBBLE else RegionKind.TEXT,
        origin=RegionOrigin.AUTO,
        bubble_box=box(region.bubble_box),
        text_box=box(region.text_box),
        score=round(region.score, 4),
        review=ReviewState.PENDING,
        edited=False,
    )


def merge_detection(
    doc: ChapterRegions, detected: list[Region], info: DetectionInfo, rtl: bool = False
) -> ChapterRegions:
    kept = [r for r in doc.regions if _is_human(r)]
    kept_boxes = [tuple(outer_box(r)) for r in kept]
    suppressed = [tuple(b) for b in doc.suppressed]

    added: list[ReviewRegion] = []
    for region in detected:
        box = region.box
        if any(iou(box, k) >= KEEP_IOU or overlap_small(box, k) >= KEEP_CONTAIN for k in kept_boxes):
            continue
        if any(iou(box, s) >= SUPPRESS_IOU for s in suppressed):
            continue
        added.append(to_review_region(region))

    regions = reading_order([*kept, *added], outer_box, rtl=rtl)
    # New regions nobody has looked at yet: the chapter needs another look.
    reviewed_at = None if added else doc.reviewed_at
    return doc.model_copy(update={"regions": regions, "detection": info, "reviewed_at": reviewed_at})
