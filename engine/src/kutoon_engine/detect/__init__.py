"""Region detection: bubbles, text inside bubbles, free text (dialogue, narration, SFX)."""

from kutoon_engine.detect.grouping import GroupingConfig, Region, RegionKind, group_regions, reading_order
from kutoon_engine.detect.postfilter import PostFilterConfig, postfilter
from kutoon_engine.detect.regions import Detection, RegionClass
from kutoon_engine.detect.rtdetr import RtDetrDetector
from kutoon_engine.detect.tiling import TilingConfig, detect_strip, plan_tiles

__all__ = [
    "Detection",
    "GroupingConfig",
    "PostFilterConfig",
    "Region",
    "RegionClass",
    "RegionKind",
    "RtDetrDetector",
    "TilingConfig",
    "detect_strip",
    "group_regions",
    "plan_tiles",
    "postfilter",
    "reading_order",
]
