"""Translated previews for the editor (M5 P3): a slice, or a band of it, rendered on request.

Decoded slices and automatic layouts are kept per chapter, so moving or restyling a text re-renders
in milliseconds; a slice's cached pixels are dropped when its clean image changes on disk (a re-erase
or a brush touch-up).
"""

from __future__ import annotations

import io
import math
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np
from PIL import Image

from kutoon_engine.review.geometry import apply_homography
from kutoon_engine.schemas import LetteringBox, ReviewRegion, StripLayout, TypesetDefaults
from kutoon_engine.typeset import vertical as vt
from kutoon_engine.typeset.layout import Typesetter, text_frame
from kutoon_engine.typeset.lettering import Fonts, LetteringCache, SliceImages, hex_color, letter
from kutoon_engine.typeset.render import render_slice
from kutoon_engine.typeset.warp import frame_angle

#: Chapters kept warm (decoded slices are large: ~50 MB per 1000×16000 slice pair).
MAX_CHAPTERS = 2
MAX_SLICES = 24


class ChapterPreview:
    def __init__(self, layout: StripLayout, clean_folder: str) -> None:
        self.layout = layout
        self.clean_folder = clean_folder
        self.cache = LetteringCache()
        self._slices: OrderedDict[int, tuple[float, SliceImages]] = OrderedDict()
        self._lock = threading.Lock()

    def _clean_path(self, index: int) -> Path:
        s = self.layout.slices[index]
        return Path(self.layout.root) / self.clean_folder / f"{Path(s.file).stem}.png"

    def slice(self, index: int) -> SliceImages | None:
        """The slice's pixels: its clean image, or the original before any 去字 (manual lettering
        is previewed on the page as it is)."""
        path = self._clean_path(index)
        if not path.is_file():
            path = Path(self.layout.root) / self.layout.slices[index].file
            if not path.is_file():
                return None
        mtime = path.stat().st_mtime
        with self._lock:
            hit = self._slices.get(index)
            if hit is not None and hit[0] == mtime:
                self._slices.move_to_end(index)
                return hit[1]
        s = self.layout.slices[index]
        clean = np.asarray(Image.open(path).convert("RGB"))
        original_path = Path(self.layout.root) / s.file
        original = np.asarray(Image.open(original_path).convert("RGB")) if original_path.is_file() else None
        images = SliceImages(s.file, clean, original, s.scale, s.offset_y, s.strip_height)
        with self._lock:
            self._slices[index] = (mtime, images)
            while len(self._slices) > MAX_SLICES:
                self._slices.popitem(last=False)
        return images

    def neighbours(self, index: int) -> list[SliceImages]:
        """The slice and the ones next to it (an SFX across a seam is measured on both)."""
        out = []
        for i in (index - 1, index, index + 1):
            if 0 <= i < len(self.layout.slices):
                images = self.slice(i)
                if images is not None:
                    out.append(images)
        return out

    def render(
        self,
        index: int,
        regions: list[ReviewRegion],
        defaults: TypesetDefaults,
        fonts: Fonts,
        rows: tuple[int, int] | None = None,
        quality: int = 90,
    ) -> bytes | None:
        images = self.slice(index)
        if images is None:
            return None
        pixels = render_slice(
            images,
            regions,
            self.layout.width,
            slices=self.neighbours(index),
            defaults=defaults,
            fonts=fonts,
            rows=rows,
            cache=self.cache,
        )
        out = io.BytesIO()
        Image.fromarray(pixels).save(out, "JPEG", quality=quality)
        return out.getvalue()

    def lettering(
        self, index: int, regions: list[ReviewRegion], defaults: TypesetDefaults, fonts: Fonts
    ) -> list[LetteringBox] | None:
        """Where each text of this slice is lettered: its centre, block size, font size, lines and turn
        (strip pixels), for the editor's handles."""
        images = self.slice(index)
        if images is None:
            return None
        setter = Typesetter()
        slices = self.neighbours(index)
        top, bottom = images.offset_y, images.offset_y + images.strip_height
        out = []
        for region in regions:
            area, _shape = text_frame(region)
            if area.max_y <= top or area.y >= bottom:
                continue
            drawn = letter(region, images, self.layout.width, defaults, fonts, setter, slices, self.cache)
            if drawn is None or not drawn.lines:
                continue
            n = len(drawn.lines)
            widths = [setter.width(line, drawn.font_size, drawn.style) for line in drawn.lines]
            spread = 0.0
            center_x = drawn.area.mid_x
            if drawn.line_centers:
                spread = max(drawn.line_centers) - min(drawn.line_centers)
                center_x = (max(drawn.line_centers) + min(drawn.line_centers)) / 2
            width = max(widths) + abs(drawn.stagger) * (n - 1) + spread
            center_y = drawn.area.mid_y
            height = n * drawn.line_height
            if drawn.vertical:
                center_x, center_y, width, height = vt.block(drawn)
            turned = frame_angle(region)
            if drawn.warp is not None:  # a turned or distorted box: where the centre lands on it
                ((center_x, center_y),) = apply_homography(drawn.warp, [(center_x, center_y)])
            out.append(
                LetteringBox(
                    id=region.id,
                    center_x=center_x,
                    center_y=center_y,
                    width=width,
                    height=height,
                    font_size=drawn.font_size,
                    lines=list(drawn.lines),
                    rotation=math.degrees(drawn.rotation) + turned,
                    frame_angle=turned,
                    vertical=drawn.vertical,
                    font=drawn.style.font_name,
                    color=hex_color(drawn.style.fill),
                    opacity=round(drawn.style.fill[3], 3),
                    stroke_color=hex_color(drawn.style.stroke) if drawn.style.stroke is not None else None,
                    stroke_width=round(drawn.style.stroke_ratio, 3) if drawn.style.stroke is not None else 0.0,
                    line_spacing=round(drawn.line_height / max(drawn.font_size, 1), 3),
                )
            )
        return out


class PreviewCache:
    """One ChapterPreview per chapter (and clean folder), the most recent few kept."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chapters: OrderedDict[tuple[str, str, int], ChapterPreview] = OrderedDict()

    def get(self, layout: StripLayout, clean_folder: str) -> ChapterPreview:
        key = (layout.root, clean_folder, hash(tuple((s.file, s.height) for s in layout.slices)))
        with self._lock:
            hit = self._chapters.get(key)
            if hit is None:
                hit = ChapterPreview(layout, clean_folder)
                self._chapters[key] = hit
                while len(self._chapters) > MAX_CHAPTERS:
                    self._chapters.popitem(last=False)
            self._chapters.move_to_end(key)
            return hit
