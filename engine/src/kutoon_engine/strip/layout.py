"""Scan a chapter folder and place its slices on a virtual strip."""

from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from kutoon_engine.schemas import StripLayout, StripSlice

log = logging.getLogger(__name__)

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"})

# Long single-image webtoons easily exceed Pillow's default decompression-bomb
# limit (~89 MP). 800 x 400_000 px is far beyond any real chapter.
Image.MAX_IMAGE_PIXELS = 800 * 400_000

# EXIF orientations that swap width and height (90/270 degree rotations).
_TRANSPOSING_ORIENTATIONS = frozenset({5, 6, 7, 8})
_EXIF_ORIENTATION = 0x0112

_DIGITS = re.compile(r"(\d+)")


class StripError(Exception):
    """A chapter path that cannot be turned into a strip."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def natural_key(name: str) -> list[str | int]:
    """Sort key so that `2.jpg` < `10.jpg` and `ep1_002` < `ep1_010`.

    `re.split` with a capture group alternates text/digits starting with text,
    so ints and strs always line up position by position and never get compared.
    """
    parts: list[str | int] = []
    for i, part in enumerate(_DIGITS.split(name)):
        parts.append(int(part) if i % 2 else part.casefold())
    return parts


def _image_size(path: Path) -> tuple[int, int]:
    """Native (width, height) after EXIF orientation, read from the header only."""
    with Image.open(path) as im:
        width, height = im.size
        orientation = im.getexif().get(_EXIF_ORIENTATION, 1)
    if orientation in _TRANSPOSING_ORIENTATIONS:
        width, height = height, width
    return width, height


def _candidate_files(path: Path) -> tuple[Path, list[Path]]:
    if path.is_file():
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            raise StripError("invalidRequest", f"not a supported image: {path.name}")
        return path.parent, [path]
    if not path.is_dir():
        raise StripError("notFound", f"no such file or folder: {path}")
    files = [
        p for p in path.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in IMAGE_SUFFIXES
    ]
    files.sort(key=lambda p: natural_key(p.name))
    return path, files


def _common_width(widths: list[int]) -> int:
    """Most frequent width; ties go to the wider one so nothing is downscaled needlessly."""
    counts = Counter(widths)
    return max(counts, key=lambda w: (counts[w], w))


def build_layout(path: str | Path) -> StripLayout:
    raw = Path(path).expanduser()
    if not raw.is_absolute():
        raise StripError("invalidRequest", "path must be absolute")
    root, files = _candidate_files(raw.resolve())

    sized: list[tuple[Path, int, int]] = []
    skipped: list[str] = []
    for file in files:
        try:
            width, height = _image_size(file)
        except (UnidentifiedImageError, OSError, SyntaxError) as exc:
            log.warning("skipping unreadable image %s: %s", file.name, type(exc).__name__)
            skipped.append(file.name)
            continue
        sized.append((file, width, height))

    if not sized:
        raise StripError("noImages", f"no readable images in {root}")

    strip_width = _common_width([w for _, w, _ in sized])
    slices: list[StripSlice] = []
    offset = 0
    for index, (file, width, height) in enumerate(sized):
        scale = strip_width / width
        strip_height = max(1, round(height * scale))
        slices.append(
            StripSlice(
                index=index,
                file=file.name,
                width=width,
                height=height,
                scale=scale,
                offset_y=offset,
                strip_height=strip_height,
            )
        )
        offset += strip_height

    return StripLayout(root=str(root), width=strip_width, height=offset, slices=slices, skipped=skipped)
