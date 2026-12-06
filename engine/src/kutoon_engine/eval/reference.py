"""Derive ground-truth "translated text" regions by diffing a raw chapter against its scanlation.

The scanlation is re-laid-out (panels drift vertically by hundreds of pixels
along the chapter), so we first track the vertical offset band by band on a
downscaled grayscale strip, then diff each raw band against the aligned
reference band with a small spatial tolerance. Whatever still differs is
where the translator replaced text: dialogue, narration and SFX alike.

Limitations (by design, this is an evaluation aid, not part of the pipeline):
- text the translator left untranslated (signs, logos) is not in the ground truth;
- bands whose best alignment is still poor are reported as unreliable and excluded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from kutoon_engine.detect.regions import Box
from kutoon_engine.strip.reader import StripReader

_READ_BAND = 8000


@dataclass
class ReferenceConfig:
    track_scale: int = 4  # alignment runs at 1/track_scale resolution
    track_window: int = 800  # px (full res) per alignment band
    track_step: int = 400  # px (full res) between band starts
    track_search: int = 240  # px (full res) searched around the previous offset
    min_band_std: float = 8.0  # flat gutters carry no alignment information
    unreliable_residual: float = 22.0  # mean abs gray error above which a band is excluded
    diff_scale: int = 2  # diffing runs at 1/diff_scale resolution
    refine: int = 6  # +- px (diff resolution) of per-band dx/dy refinement after coarse tracking
    tolerance: int = 2  # +- px (diff resolution) of slack when comparing
    diff_threshold: int = 45  # gray levels
    join_px: int = 21  # closing kernel (diff resolution) that joins glyphs into text blocks
    min_area: int = 200  # px^2 (diff resolution)
    min_thickness: int = 8  # px (diff resolution): thinner components are misalignment slivers
    min_fill: float = 0.3  # component area / bbox area; panel-frame outlines are hollow
    max_upright: float = 3.0  # h / w above this (and narrow) is a panel-edge strip: webtoon text is horizontal
    upright_max_width: int = 30  # px (diff resolution)


@dataclass
class ReferenceResult:
    regions: list[Box]  # raw strip coordinates
    unreliable: list[tuple[int, int]]  # raw strip [y0, y1) bands excluded from scoring
    offsets: list[tuple[int, int | None, float | None]] = field(default_factory=list)  # (y, dy, residual)


def _gray_strip(reader: StripReader, scale: int, width: int) -> np.ndarray:
    """Whole strip as grayscale at 1/scale, resampled to `width` columns."""
    parts = []
    height = reader.layout.height
    for y in range(0, height, _READ_BAND):
        band = reader.crop(y, min(height, y + _READ_BAND)).convert("L")
        rows = max(1, round(band.height / scale))
        parts.append(np.asarray(band.resize((width, rows)), dtype=np.float32))
    return np.vstack(parts)


def track_offsets(raw: np.ndarray, ref: np.ndarray, cfg: ReferenceConfig) -> list[tuple[int, int | None, float | None]]:
    """(raw_row, ref_row - raw_row, residual) per band, in the downscaled grid."""
    win = cfg.track_window // cfg.track_scale
    step = cfg.track_step // cfg.track_scale
    search = cfg.track_search // cfg.track_scale
    prev = 0
    out: list[tuple[int, int | None, float | None]] = []
    for y in range(0, raw.shape[0] - win + 1, step):
        a = raw[y : y + win]
        if a.std() < cfg.min_band_std:
            out.append((y, None, None))
            continue
        best: tuple[float, int] | None = None
        for dy in range(prev - search, prev + search + 1):
            if y + dy < 0 or y + dy + win > ref.shape[0]:
                continue
            err = float(np.mean(np.abs(a - ref[y + dy : y + dy + win])))
            if best is None or err < best[0]:
                best = (err, dy)
        if best is None:
            out.append((y, None, None))
            continue
        prev = best[1]
        out.append((y, best[1], best[0]))
    return out


def _interpolate(offsets: list[tuple[int, int | None, float | None]], rows: int) -> np.ndarray:
    known = [(y, dy) for y, dy, _ in offsets if dy is not None]
    if not known:
        return np.zeros(rows, dtype=np.float32)
    ys, dys = zip(*known, strict=True)
    return np.interp(np.arange(rows), np.array(ys, dtype=np.float32), np.array(dys, dtype=np.float32))


def _tolerant_diff(a: np.ndarray, b_padded: np.ndarray, tol: int) -> np.ndarray:
    """min over shifts in [-tol, tol]^2 of |a - shifted b|; b_padded has `tol` px margin on every side."""
    h, w = a.shape
    best = np.full((h, w), 255, dtype=np.int16)
    a16 = a.astype(np.int16)
    for dy in range(2 * tol + 1):
        for dx in range(2 * tol + 1):
            np.minimum(best, np.abs(a16 - b_padded[dy : dy + h, dx : dx + w].astype(np.int16)), out=best)
    return best


def build_reference(raw: StripReader, ref: StripReader, cfg: ReferenceConfig | None = None) -> ReferenceResult:
    cfg = cfg or ReferenceConfig()
    width = raw.layout.width

    # 1. Track the drift at low resolution.
    small_w = width // cfg.track_scale
    raw_small = _gray_strip(raw, cfg.track_scale, small_w)
    ref_small = _gray_strip(ref, cfg.track_scale, small_w)
    offsets = track_offsets(raw_small, ref_small, cfg)

    unreliable: list[tuple[int, int]] = []
    for y, dy, err in offsets:
        if dy is not None and err is not None and err > cfg.unreliable_residual:
            unreliable.append((y * cfg.track_scale, (y + cfg.track_window // cfg.track_scale) * cfg.track_scale))

    # 2. Diff at medium resolution with the interpolated per-row offset.
    s = cfg.diff_scale
    dw = width // s
    raw_mid = _gray_strip(raw, s, dw).astype(np.uint8)
    ref_mid = _gray_strip(ref, s, dw).astype(np.uint8)
    row_offset = _interpolate(offsets, raw_small.shape[0]) * cfg.track_scale / s  # mid-res rows
    tol = cfg.tolerance

    mask = np.zeros_like(raw_mid)
    band = cfg.track_step // s
    m = cfg.refine
    ref_wide = cv2.copyMakeBorder(ref_mid, tol + m, tol + m, tol + m, tol + m, cv2.BORDER_REPLICATE)
    for y0 in range(0, raw_mid.shape[0], band):
        y1 = min(raw_mid.shape[0], y0 + band)
        a = raw_mid[y0:y1]
        coarse = round(float(row_offset[min(len(row_offset) - 1, (y0 * s) // cfg.track_scale)]))
        # Refine dx/dy for this band: scanlations also shift panels sideways by a few px.
        best: tuple[float, int, int] | None = None
        for ry in range(-m, m + 1):
            r0 = y0 + coarse + ry + m + tol
            if r0 < 0 or r0 + (y1 - y0) > ref_wide.shape[0]:
                continue
            for rx in range(-m, m + 1, 2):
                b = ref_wide[r0 : r0 + (y1 - y0), m + tol + rx : m + tol + rx + dw]
                err = float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16))))
                if best is None or err < best[0]:
                    best = (err, ry, rx)
        if best is None:
            continue
        _, ry, rx = best
        r0 = y0 + coarse + ry + m
        c0 = m + rx
        if r0 < 0 or r0 + (y1 - y0) + 2 * tol > ref_wide.shape[0]:
            continue
        window = ref_wide[r0 : r0 + (y1 - y0) + 2 * tol, c0 : c0 + dw + 2 * tol]
        diff = _tolerant_diff(a, window, tol)
        mask[y0:y1] = (diff > cfg.diff_threshold).astype(np.uint8) * 255

    # 3. Clean up and group into blocks.
    # No opening here: dialogue strokes are only 2-3 px thick at this scale and would vanish.
    # Misalignment slivers are dropped by the thickness filter after closing.
    mask = cv2.morphologyEx(
        mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (cfg.join_px, cfg.join_px))
    )
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    regions: list[Box] = []
    for i in range(1, count):
        x, y, w, h, a = stats[i]
        if a < cfg.min_area or min(w, h) < cfg.min_thickness:
            continue
        if a / float(w * h) < cfg.min_fill:
            continue
        if h > cfg.max_upright * w and w < cfg.upright_max_width:
            continue
        regions.append((float(x * s), float(y * s), float((x + w) * s), float((y + h) * s)))

    full_offsets = [(y * cfg.track_scale, None if dy is None else dy * cfg.track_scale, err) for y, dy, err in offsets]
    return ReferenceResult(regions=regions, unreliable=unreliable, offsets=full_offsets)
