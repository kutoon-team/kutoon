"""Virtual webtoon strip: a chapter's slice images stacked into one coordinate space.

Detection and OCR work in *strip coordinates* so a bubble cut in half by two
slice files is still one bubble. Nothing is stitched in memory up front:
`StripReader.crop` decodes only the slices a requested band touches.
"""

from kutoon_engine.strip.layout import IMAGE_SUFFIXES, StripError, build_layout, natural_key
from kutoon_engine.strip.reader import SlicePiece, StripReader

__all__ = [
    "IMAGE_SUFFIXES",
    "SlicePiece",
    "StripError",
    "StripReader",
    "build_layout",
    "natural_key",
]
