"""Detect on a tall virtual strip by sliding square tiles and merging the results.

Tiles are `width x tile_height` bands (square by default, matching training,
where tall webtoons were split vertically and resized to 640). Consecutive
tiles overlap by `overlap`, so any region shorter than the overlap appears
whole in at least one tile. A detection that touches an *interior* tile edge
is a truncated copy of something seen whole elsewhere and is dropped; what
remains is de-duplicated per class.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass

from kutoon_engine.detect.regions import Detection, RegionClass, iou, overlap_small
from kutoon_engine.detect.rtdetr import RtDetrDetector
from kutoon_engine.runtime import timing
from kutoon_engine.strip.reader import StripReader

Progress = Callable[[int, int], None]


@dataclass(frozen=True)
class TilingConfig:
    tile_height: int | None = None  # default: strip width (square tiles)
    overlap: float = 0.5  # fraction of tile height shared with the next tile
    edge_margin: float = 3.0  # px: a box this close to an interior edge counts as truncated
    batch: int = 1  # ONNX Runtime CPU: batching RT-DETR is ~2.7x slower per tile than batch 1
    min_score: float = 0.05  # keep low-confidence detections; thresholds are chosen downstream
    nms_iou: float = 0.5
    nms_contain: float = 0.85  # same-class box mostly inside a higher-scoring one is a duplicate


def plan_tiles(strip_height: int, tile_height: int, overlap: float) -> list[tuple[int, int]]:
    """Evenly spaced [y0, y1) bands covering the strip, last band flush with the bottom."""
    if strip_height <= tile_height:
        return [(0, strip_height)]
    stride = max(1, int(tile_height * (1 - overlap)))
    count = math.ceil((strip_height - tile_height) / stride) + 1
    step = (strip_height - tile_height) / (count - 1)
    return [(round(i * step), round(i * step) + tile_height) for i in range(count)]


def _truncated(det: Detection, band: tuple[int, int], strip_height: int, margin: float, guaranteed: float) -> bool:
    """True for a cut-off copy of a region that is guaranteed to appear whole in a neighbouring tile.

    Bubbles taller than the overlap (`guaranteed`) may never fit in one tile; those are kept
    even when they touch an edge, and the per-class merge collapses their copies.
    """
    _, y0, _, y1 = det.box
    # Only bubbles get the exemption: free text this tall does not occur in webtoon dialogue,
    # and edge-touching tall `text_free` boxes were starfield / texture false positives.
    if det.label is RegionClass.BUBBLE and y1 - y0 >= guaranteed:
        return False
    top_interior = band[0] > 0 and y0 <= band[0] + margin
    bottom_interior = band[1] < strip_height and y1 >= band[1] - margin
    return top_interior or bottom_interior


def merge_detections(dets: list[Detection], nms_iou: float, nms_contain: float) -> list[Detection]:
    """Greedy per-class NMS that also suppresses same-class boxes contained in a better one."""
    kept: list[Detection] = []
    for det in sorted(dets, key=lambda d: d.score, reverse=True):
        if any(
            k.label == det.label and (iou(k.box, det.box) >= nms_iou or overlap_small(k.box, det.box) >= nms_contain)
            for k in kept
        ):
            continue
        kept.append(det)
    return sorted(kept, key=lambda d: (d.box[1], d.box[0]))


def detect_strip(
    reader: StripReader,
    detector: RtDetrDetector,
    config: TilingConfig | None = None,
    progress: Progress | None = None,
) -> list[Detection]:
    """All detections on the strip, in strip coordinates, merged across tiles."""
    config = config or TilingConfig()
    layout = reader.layout
    tile_height = config.tile_height or layout.width
    bands = plan_tiles(layout.height, tile_height, config.overlap)
    # Smallest actual overlap between consecutive bands (even spacing can make it larger than asked).
    guaranteed = min((a[1] - b[0] for a, b in itertools.pairwise(bands)), default=tile_height)

    candidates: list[Detection] = []
    for start in range(0, len(bands), config.batch):
        chunk = bands[start : start + config.batch]
        with timing.stage("detect.read"):
            images = [reader.crop(y0, y1) for y0, y1 in chunk]
        with timing.stage("detect.infer"):
            results = detector.detect(images, min_score=config.min_score)
        for band, dets in zip(chunk, results, strict=True):
            for det in dets:
                shifted = det.shifted(dy=band[0])
                truncated = _truncated(
                    shifted, band, layout.height, config.edge_margin, guaranteed - config.edge_margin
                )
                if len(bands) > 1 and truncated:
                    continue
                candidates.append(shifted)
        if progress:
            progress(min(start + config.batch, len(bands)), len(bands))

    with timing.stage("detect.merge"):
        return merge_detections(candidates, config.nms_iou, config.nms_contain)
