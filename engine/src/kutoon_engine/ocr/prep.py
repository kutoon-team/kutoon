"""Crop a region for OCR the way the evaluation found works best for Apple Vision."""

from __future__ import annotations

from PIL import Image, ImageOps

from kutoon_engine.schemas import ReviewRegion
from kutoon_engine.strip.reader import StripReader

CROP_PAD = 8  # px of context around the text box
BUBBLE_INSET = 0.12  # bubbles without a text box: OCR the inner 76% of the bubble
MIN_SIDE = 160  # upscale so the short side is at least this many px
BORDER = 0.35  # extra margin (fraction of the long side) in the crop's corner colour


def crop_for_ocr(reader: StripReader, region: ReviewRegion) -> Image.Image | None:
    """Padded and upscaled crop (best for most regions)."""
    image = raw_crop(reader, region)
    return None if image is None else enhance(image)


def raw_crop(reader: StripReader, region: ReviewRegion) -> Image.Image | None:
    """Plain crop with a little context; the fallback when the enhanced crop reads nothing."""
    if region.text_box is not None:
        x0, y0, x1, y1 = region.text_box
    elif region.bubble_box is not None:
        bx0, by0, bx1, by1 = region.bubble_box
        dx, dy = (bx1 - bx0) * BUBBLE_INSET, (by1 - by0) * BUBBLE_INSET
        x0, y0, x1, y1 = bx0 + dx, by0 + dy, bx1 - dx, by1 - dy
    else:
        return None
    width, height = reader.layout.width, reader.layout.height
    x0, y0 = max(0, int(x0 - CROP_PAD)), max(0, int(y0 - CROP_PAD))
    x1, y1 = min(width, int(x1 + CROP_PAD)), min(height, int(y1 + CROP_PAD))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return reader.crop(y0, y1).crop((x0, 0, x1, y1 - y0))


def enhance(image: Image.Image) -> Image.Image:
    # Vision misses large glyphs that touch the crop edge ("으, 아!") and tiny text: pad and upscale.
    scale = max(1.0, MIN_SIDE / min(image.size))
    if scale > 1:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    return ImageOps.expand(image, border=int(max(image.size) * BORDER), fill=image.getpixel((0, 0)))
