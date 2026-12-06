"""Human review of detected regions: storage, edits and re-detection merging.

The engine is the single writer of `<chapter>/.comic_translate/regions.json`;
the app sends edit operations and always gets the whole document back.
"""

from kutoon_engine.review.edits import EditError, apply_ops
from kutoon_engine.review.merge import merge_detection
from kutoon_engine.review.store import RegionStore, layout_hash

__all__ = ["EditError", "RegionStore", "apply_ops", "layout_hash", "merge_detection"]
