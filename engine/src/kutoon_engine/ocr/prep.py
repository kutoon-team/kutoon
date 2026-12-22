"""Crop a region for OCR the way the evaluation found works best for Apple Vision."""

from __future__ import annotations

from PIL import Image, ImageOps

from kutoon_engine.review.geometry import homography, outer_key, quad_bounds, quad_frame, rect_corners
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
    if getattr(region, "quad", None) is not None and outer_key(region) == "text_box":
        return _straightened(reader, region)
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


def _straightened(reader: StripReader, region: ReviewRegion) -> Image.Image | None:
    """A turned or distorted text box read level: its quad mapped onto an upright rectangle."""
    assert region.quad is not None
    _, _, w, h, _ = quad_frame(region.quad)
    width, height = reader.layout.width, reader.layout.height
    bx0, by0, bx1, by1 = quad_bounds(region.quad)
    x0, y0 = max(0, int(bx0 - CROP_PAD)), max(0, int(by0 - CROP_PAD))
    x1, y1 = min(width, int(bx1 + CROP_PAD)), min(height, int(by1 + CROP_PAD))
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    crop = reader.crop(y0, y1).crop((x0, 0, x1, y1 - y0))
    size = (round(w) + 2 * CROP_PAD, round(h) + 2 * CROP_PAD)
    out = rect_corners(CROP_PAD, CROP_PAD, CROP_PAD + w, CROP_PAD + h)
    back = homography(out, [(x - x0, y - y0) for x, y in region.quad])  # output pixel -> crop pixel
    coeffs = tuple(float(v) for v in (back / back[2, 2]).reshape(-1)[:8])
    fill = crop.getpixel((0, 0))
    return crop.transform(size, Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC, fillcolor=fill)


def enhance(image: Image.Image) -> Image.Image:
    # Vision misses large glyphs that touch the crop edge ("으, 아!") and tiny text: pad and upscale.
    scale = max(1.0, MIN_SIDE / min(image.size))
    if scale > 1:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    return ImageOps.expand(image, border=int(max(image.size) * BORDER), fill=image.getpixel((0, 0)))
