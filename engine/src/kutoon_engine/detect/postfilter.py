"""Cheap rules that remove detector false positives seen on Korean webtoons.

Measured on samples/作品W1/第01话 (fp32 RT-DETR, imagenet norm):
nearly all real false positives were low-score `text_free` boxes on
- thin vertical strips along page / panel edges (webtoon text is horizontal),
- flat regions (solid black gutters) that cannot contain glyphs,
- windows, stars and props, which a higher `text_free` threshold removes.
`text_bubble` detections inside speech bubbles were reliable even at low scores.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from kutoon_engine.detect.regions import Detection, RegionClass
from kutoon_engine.strip.reader import StripReader


@dataclass(frozen=True)
class PostFilterConfig:
    min_score: dict[RegionClass, float] | None = None  # per-class thresholds (defaults below)
    min_text_width: float = 30.0  # px
    max_text_aspect: float = 6.0  # height / width
    min_text_std: float = 12.0  # gray-level std inside the box; flat boxes hold no glyphs


DEFAULT_MIN_SCORE: dict[RegionClass, float] = {
    RegionClass.BUBBLE: 0.3,
    RegionClass.TEXT_BUBBLE: 0.15,
    RegionClass.TEXT_FREE: 0.3,
}


def _flat(reader: StripReader, det: Detection, min_std: float) -> bool:
    x0, y0, x1, y1 = (round(v) for v in det.box)
    if y1 - y0 < 2 or x1 - x0 < 2:
        return True
    patch = np.asarray(reader.crop(y0, y1).crop((x0, 0, x1, y1 - y0)).convert("L"), dtype=np.float32)
    return float(patch.std()) < min_std


def postfilter(dets: list[Detection], reader: StripReader, config: PostFilterConfig | None = None) -> list[Detection]:
    config = config or PostFilterConfig()
    thresholds = config.min_score or DEFAULT_MIN_SCORE
    kept: list[Detection] = []
    for det in dets:
        if det.score < thresholds.get(det.label, 0.3):
            continue
        if det.label in (RegionClass.TEXT_BUBBLE, RegionClass.TEXT_FREE):
            width = det.box[2] - det.box[0]
            height = det.box[3] - det.box[1]
            if width < config.min_text_width or height > config.max_text_aspect * width:
                continue
            if _flat(reader, det, config.min_text_std):
                continue
        kept.append(det)
    return kept
