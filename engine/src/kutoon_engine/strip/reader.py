"""Read arbitrary horizontal bands of a virtual strip and map strip coordinates back to slices."""

from __future__ import annotations

import bisect
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from kutoon_engine.schemas import StripLayout


@dataclass(frozen=True)
class SlicePiece:
    """The part of a strip-space box that falls on one slice, in that slice's native pixels."""

    slice_index: int
    box: tuple[int, int, int, int]  # (x0, y0, x1, y1), native pixels, end-exclusive


class StripReader:
    """Thread-safe band reader with a small LRU cache of decoded, width-normalized slices.

    A decoded 800 x 12000 RGB slice is ~29 MB, so the default cache of 4 slices
    stays around 100-150 MB even for very tall slices.
    """

    def __init__(self, layout: StripLayout, cache_slices: int = 4) -> None:
        self.layout = layout
        self._root = Path(layout.root)
        self._offsets = [s.offset_y for s in layout.slices]
        self._cache: OrderedDict[int, Image.Image] = OrderedDict()
        self._cache_size = max(1, cache_slices)
        self._lock = threading.Lock()

    # -- coordinate mapping -------------------------------------------------

    def slice_at(self, y: float) -> int:
        """Index of the slice containing strip row `y` (clamped to the strip)."""
        y = min(max(y, 0), self.layout.height - 1)
        return bisect.bisect_right(self._offsets, y) - 1

    def to_native(self, x: float, y: float) -> tuple[int, float, float]:
        """Strip point -> (slice index, native x, native y)."""
        index = self.slice_at(y)
        s = self.layout.slices[index]
        return index, x / s.scale, (y - s.offset_y) / s.scale

    def split_box(self, box: tuple[float, float, float, float]) -> list[SlicePiece]:
        """Split a strip-space box into per-slice native boxes (for inpainting and write-back)."""
        x0, y0, x1, y1 = box
        y0 = max(y0, 0)
        y1 = min(y1, self.layout.height)
        if y1 <= y0 or x1 <= x0:
            return []
        pieces: list[SlicePiece] = []
        for index in range(self.slice_at(y0), self.slice_at(y1 - 1) + 1):
            s = self.layout.slices[index]
            top = max(y0, s.offset_y) - s.offset_y
            bottom = min(y1, s.offset_y + s.strip_height) - s.offset_y
            native = (
                max(0, int(x0 / s.scale)),
                max(0, int(top / s.scale)),
                min(s.width, round(x1 / s.scale)),
                min(s.height, round(bottom / s.scale)),
            )
            if native[2] > native[0] and native[3] > native[1]:
                pieces.append(SlicePiece(slice_index=index, box=native))
        return pieces

    # -- pixels ---------------------------------------------------------------

    def crop(self, y0: int, y1: int) -> Image.Image:
        """RGB band covering strip rows [y0, y1), `layout.width` wide."""
        y0 = max(0, y0)
        y1 = min(self.layout.height, y1)
        if y1 <= y0:
            raise ValueError(f"empty band [{y0}, {y1})")
        band = Image.new("RGB", (self.layout.width, y1 - y0))
        for index in range(self.slice_at(y0), self.slice_at(y1 - 1) + 1):
            s = self.layout.slices[index]
            top = max(y0, s.offset_y)
            bottom = min(y1, s.offset_y + s.strip_height)
            image = self._slice_image(index)  # already normalized to the strip width
            band.paste(image.crop((0, top - s.offset_y, image.width, bottom - s.offset_y)), (0, top - y0))
        return band

    def _slice_image(self, index: int) -> Image.Image:
        with self._lock:
            cached = self._cache.get(index)
            if cached is not None:
                self._cache.move_to_end(index)
                return cached
        image = self._decode(index)
        with self._lock:
            self._cache[index] = image
            self._cache.move_to_end(index)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return image

    def _decode(self, index: int) -> Image.Image:
        s = self.layout.slices[index]
        with Image.open(self._root / s.file) as im:
            image = ImageOps.exif_transpose(im).convert("RGB")
        if image.size != (s.width, s.height):
            raise RuntimeError(f"{s.file} changed on disk since the layout was built")
        if s.scale != 1:
            image = image.resize((self.layout.width, s.strip_height), Image.Resampling.LANCZOS)
        return image
