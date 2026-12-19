"""Chapter export from the engine (M5 P2): every slice rendered with its translations, the product
mark added below it, written to `<series>/译图/<chapter in the reader's language>/`.

JPEG by default (the user wants no CBZ, 2026-11-05); PNG and WebP on request. Re-exporting
replaces only that chapter's previous output.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import skia
from PIL import Image

from kutoon_engine.naming import export_name
from kutoon_engine.schemas import ReviewRegion, StripLayout, TypesetDefaults
from kutoon_engine.typeset.fonts import FONTS
from kutoon_engine.typeset.lettering import Fonts, SliceImages
from kutoon_engine.typeset.render import render_slice

FOLDER = "译图"
VERSION_DIRS = {"raw", "raws", "ref"}
FORMATS = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}


class ExportError(RuntimeError):
    """A page could not be exported; the message is for the user (Chinese)."""


@dataclass(frozen=True)
class Watermark:
    """The product mark under every exported page: a band below the image, the art untouched."""

    text: str = "咕咚汉化"
    height_ratio: float = 0.045  # band height / page width
    min_height: int = 28
    font_name: str = "PingFangSC-Semibold"

    def band_height(self, width: int) -> int:
        return max(self.min_height, round(width * self.height_ratio))

    def apply(self, page: np.ndarray) -> np.ndarray:
        """`page` (RGB) with the band added below it."""
        h, w = page.shape[:2]
        band = self.band_height(w)
        out = np.full((h + band, w, 4), 255, np.uint8)
        out[:h, :, :3] = page[..., :3]
        out[h, :, :3] = round(0.85 * 255)  # a hairline between page and band
        surface = skia.Surface(out, colorType=skia.kRGBA_8888_ColorType)
        with surface as canvas:
            font = FONTS.font(self.font_name, band * 0.5)
            glyphs = font.textToGlyphs(self.text)
            bounds = skia.Rect.MakeEmpty()
            for r, x in zip(font.getBounds(glyphs), font.getXPos(glyphs), strict=True):
                bounds.join(r.makeOffset(x, 0))
            paint = skia.Paint(AntiAlias=True, Color=skia.Color(115, 115, 115))
            x = (w - bounds.width()) / 2 - bounds.left()
            y = h + (band - bounds.height()) / 2 - bounds.top()
            canvas.drawString(self.text, x, y, font, paint)
        snapshot = surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)
        return np.asarray(snapshot)[..., :3].copy()


STANDARD_WATERMARK = Watermark()


def chapter_title(root: Path) -> str:
    """ "第01话" rather than "raw" for the usual <series>/<chapter>/raw layout."""
    return root.parent.name if root.name.lower() in VERSION_DIRS else root.name


def series_folder(root: Path) -> Path:
    chapter = root.parent if root.name.lower() in VERSION_DIRS else root
    return chapter.parent


def output_folder(root: Path, target: str) -> Path:
    return series_folder(root) / FOLDER / export_name(chapter_title(root), target)


def _load(root: Path, clean_folder: str, s) -> SliceImages:
    clean_path = root / clean_folder / f"{Path(s.file).stem}.png"
    if not clean_path.is_file():
        raise ExportError(f"缺少去字图：{s.file}（请先去字）")
    clean = np.asarray(Image.open(clean_path).convert("RGB"))
    original_path = root / s.file
    original = np.asarray(Image.open(original_path).convert("RGB")) if original_path.is_file() else None
    return SliceImages(s.file, clean, original, s.scale, s.offset_y, s.strip_height)


def export_chapter(
    layout: StripLayout,
    regions: list[ReviewRegion],
    clean_folder: str,
    target: str,
    *,
    defaults: TypesetDefaults | None = None,
    fonts: Fonts | None = None,
    image_format: str = "jpg",
    quality: int = 92,
    watermark: Watermark | None = STANDARD_WATERMARK,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[Path, list[Path]]:
    """Writes every page; returns the folder and the files in reading order."""
    if image_format not in FORMATS:
        raise ExportError(f"不支持的格式：{image_format}")
    root = Path(layout.root)
    out = output_folder(root, target)
    slices = [_load(root, clean_folder, s) for s in layout.slices]
    staging = out.with_name(out.name + ".exporting")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    done = [0]

    def page(index: int) -> Path:
        s = slices[index]
        image = render_slice(s, regions, layout.width, slices=slices, defaults=defaults, fonts=fonts)
        if watermark is not None:
            image = watermark.apply(image)
        target_path = staging / f"{Path(s.file).stem}.{image_format}"
        options = {"quality": quality} if image_format in ("jpg", "webp") else {}
        Image.fromarray(image).save(target_path, FORMATS[image_format], **options)
        done[0] += 1
        if progress is not None:
            progress(done[0], len(slices))
        return target_path

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            files = list(pool.map(page, range(len(slices))))
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    # Replace this chapter's previous output only once every page is written.
    if out.exists():
        shutil.rmtree(out)
    staging.rename(out)
    legacy = out.parent / chapter_title(root)  # older versions used the untranslated name
    if legacy != out and legacy.is_dir():
        shutil.rmtree(legacy, ignore_errors=True)
    return out, [out / f.name for f in files]
