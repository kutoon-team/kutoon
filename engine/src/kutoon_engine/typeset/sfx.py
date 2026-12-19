"""Sound effects lettered like the original (M5 P2, port of EngineKit's SFX lettering).

The erased lettering (original vs clean image) gives the angle, extent, colour, outline and, for a
translucent face, its opacity; the translation is then set along the same line (or stacked upright
when the original was vertical) in the look Gemini matched to it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
from PIL import Image

from kutoon_engine.typeset.fonts import FONTS
from kutoon_engine.typeset.layout import (
    SFX_ACTION_JITTER,
    SFX_MAX_FONT_SIZE,
    SFX_SOFT_JITTER,
    Layout,
    Rect,
    Style,
    Typesetter,
)

WHITE = (1.0, 1.0, 1.0, 1.0)
DARK = (0.1, 0.1, 0.1, 1.0)


@dataclass(frozen=True)
class ArtStyle:
    id: str
    title: str
    font: str
    jitter: float


#: Shared with the Gemini prompt (llm.gemini.ART_STYLES) and the app's picker.
ART_STYLES = {
    s.id: s
    for s in (
        ArtStyle("sign-pen", "签字笔手写", "Yozai-Medium", 0.5),
        ArtStyle("marker", "马克笔手写", "HanziPenSC-W5", 0.6),
        ArtStyle("marker-thin", "细马克笔", "HanziPenSC-W3", 0.5),
        ArtStyle("soft-hand", "圆润小赖", "Xiaolai", 0.4),
        ArtStyle("round", "圆润手写", "HannotateSC-W7", 0.4),
        ArtStyle("clumsy", "稚拙手写", "ChillZhuo", 0.4),
        ArtStyle("pen", "钢笔潦草", "LongCang-Regular", 0.5),
        ArtStyle("brush", "毛笔重击", "STKaitiSC-Black", 0.3),
        ArtStyle("brush-run", "毛笔行书", "ZhiMangXing-Regular", 0.4),
        ArtStyle("brush-kai", "毛笔楷书", "MaShanZheng-Regular", 0.3),
        ArtStyle("weibei", "魏碑", "WeibeiSC-Bold", 0.2),
        ArtStyle("xingkai", "行楷", "STXingkaiSC-Bold", 0.3),
        ArtStyle("cursive", "草书飘逸", "LiuJianMaoCao-Regular", 0.2),
        ArtStyle("print", "印刷体", "PingFangSC-Semibold", 0.0),
    )
}


def art_style(style_id: str | None) -> ArtStyle | None:
    """The style with this id, when its font is installed here."""
    style = ART_STYLES.get(style_id or "")
    return style if style is not None and FONTS.is_installed(style.font) else None


@dataclass
class InkShape:
    cx: float
    cy: float
    angle: float  # radians, 0 = horizontal, positive turns clockwise on screen
    length: float  # extent along the text direction
    thickness: float  # extent across it
    fill: tuple[float, float, float, float]
    saturated: bool
    outlined: bool
    light_text: bool
    fill_alpha: float = 1.0
    outline: tuple[float, float, float, float] | None = None
    outline_ratio: float = 0.0


def _rgba(image: np.ndarray, w: int, h: int) -> np.ndarray:
    # Hamming resampling is the closest to Core Graphics' "medium" downsampling: of the filters
    # tried on 5 chapters it left the fewest SFX styled differently from the app (1 of 227).
    return np.asarray(
        Image.fromarray(np.ascontiguousarray(image[..., :3])).resize((w, h), Image.HAMMING), dtype=np.float64
    )


def ink_shape(
    original: np.ndarray, clean: np.ndarray, box: tuple[int, int, int, int], to_strip, level: bool, steep: bool
) -> InkShape | None:
    """Measures the erased lettering in native `box` of a slice; `to_strip(x, y, scale)` maps back."""
    x0, y0, x1, y1 = box
    a, b = original[y0:y1, x0:x1], clean[y0:y1, x0:x1]
    if a.size == 0:
        return None
    f = min(1.0, 200 / max(x1 - x0, y1 - y0))
    w, h = max(4, int((x1 - x0) * f)), max(4, int((y1 - y0) * f))
    pa, pb = _rgba(a, w, h), _rgba(b, w, h)
    diff = np.abs(pa - pb).sum(axis=2)
    ys, xs = np.nonzero(diff > 90)
    if xs.size < 40:
        return None
    rgb = pa[ys, xs] / 255
    lum = 0.2126 * rgb[:, 0] + 0.7152 * rgb[:, 1] + 0.0722 * rgb[:, 2]
    mx, mn = rgb.max(axis=1), rgb.min(axis=1)
    sat = np.where(mx < 0.25, 0, (mx - mn) / np.maximum(mx, 1e-9))
    saturated_ink, dark_ink, light_ink = sat > 0.35, lum < 0.72, lum > 0.86
    n = xs.size
    saturated = saturated_ink.sum() >= n * 0.15
    light_text = not saturated and dark_ink.sum() < n * 0.15
    body = saturated_ink if saturated else light_ink if light_text else dark_ink
    if body.sum() < 20:
        return None

    def median(v: np.ndarray) -> float:
        return float(np.sort(v)[v.size // 2])

    r, g, bl = (median(rgb[body, k]) for k in range(3))
    bx, by = xs[body].astype(np.float64), ys[body].astype(np.float64)
    mxx, myy = bx.mean(), by.mean()
    dx, dy = bx - mxx, by - myy
    cxx, cyy, cxy = (dx * dx).sum(), (dy * dy).sum(), (dx * dy).sum()
    angle = 0.5 * math.atan2(2 * cxy, cxx - cyy)
    tr, det = cxx + cyy, cxx * cyy - cxy * cxy
    root = math.sqrt(max(0.0, tr * tr / 4 - det))
    l1, l2 = tr / 2 + root, max(1e-6, tr / 2 - root)
    if level or l1 / l2 < 2.2 or (abs(angle) > math.pi * 70 / 180 and not steep):
        angle = 0.0
    if steep and angle < -math.pi * 60 / 180:
        angle += math.pi
    c, s = math.cos(angle), math.sin(angle)
    background = float((0.2126 * pb[..., 0] + 0.7152 * pb[..., 1] + 0.0722 * pb[..., 2]).mean() / 255)
    extent = (saturated_ink | dark_ink) if saturated and background > 0.45 else body
    ex, ey = xs[extent].astype(np.float64), ys[extent].astype(np.float64)
    along = np.sort((ex - mxx) * c + (ey - myy) * s)
    across = np.sort(-(ex - mxx) * s + (ey - myy) * c)

    def q(v: np.ndarray, p: float) -> float:
        return float(v[int((v.size - 1) * p)])

    ca, cc = (q(along, 0.99) + q(along, 0.01)) / 2, (q(across, 0.99) + q(across, 0.01)) / 2
    cx, cy = mxx + ca * c - cc * s, myy + ca * s + cc * c
    sx, sy, scale = to_strip(x0 + cx / f, y0 + cy / f)
    shape = InkShape(
        cx=sx,
        cy=sy,
        angle=angle,
        length=max(q(along, 0.99) - q(along, 0.01), 4) * scale / f,
        thickness=max(q(across, 0.99) - q(across, 0.01), 4) * scale / f,
        fill=(r, g, bl, 1.0),
        saturated=saturated,
        outlined=not light_text and light_ink.sum() > n * 0.08,
        light_text=light_text,
    )
    if not saturated:
        see = translucency(a, b)
        if see is not None:
            shape.fill, shape.fill_alpha, shape.outline, shape.outline_ratio = see
    return shape


def translucency(original: np.ndarray, clean: np.ndarray):
    """A face laid semi-transparently over the artwork (observed = k·clean + b) with an opaque dark
    outline, fitted on the erased pixels; None for solid ink."""
    oh, ow = original.shape[:2]
    f = min(1.0, 400 / max(ow, oh))
    w, h = max(4, int(ow * f)), max(4, int(oh * f))
    pa, pb = _rgba(original, w, h) / 255, _rgba(clean, w, h) / 255

    def lum(v: np.ndarray) -> np.ndarray:
        return 0.2126 * v[..., 0] + 0.7152 * v[..., 1] + 0.0722 * v[..., 2]

    lo, lc = lum(pa), lum(pb)
    is_outline = (lo < 0.42) & (lo < lc - 0.08)

    def grow(m: np.ndarray, r: int) -> np.ndarray:
        import cv2

        return cv2.dilate(m.astype(np.uint8), np.ones((2 * r + 1, 2 * r + 1), np.uint8)) > 0

    near, edge = grow(is_outline, 7), grow(is_outline, 1)
    spread = pa.max(axis=2) - pa.min(axis=2)
    face = ~is_outline & near & ~edge & (np.abs(lo - lc) > 0.08) & (spread < 0.12)
    if face.sum() < 150:
        return None
    face_o, face_c = pa[face], pb[face]
    lfo, lfc = lum(face_o), lum(face_c)
    bands = []
    for band in range(10):
        b0 = band / 10
        sel = (lfc >= b0) & (lfc < b0 + 0.1)
        if sel.sum() < 20:
            continue
        ys = np.sort(lfo[sel])
        bands.append((b0 + 0.05, float(ys[ys.size // 2]), float(sel.sum())))
    if len(bands) < 3 or bands[-1][0] - bands[0][0] <= 0.25:
        return None
    n = sum(b[2] for b in bands)
    mx = sum(b[0] * b[2] for b in bands) / n
    my = sum(b[1] * b[2] for b in bands) / n
    sxx = sum((b[0] - mx) ** 2 * b[2] for b in bands)
    sxy = sum((b[0] - mx) * (b[1] - my) * b[2] for b in bands)
    k = sxy / sxx
    if not 0.12 < k < 0.85:
        return None
    alpha = 1 - k

    def median(v: np.ndarray) -> float:
        return float(np.sort(v)[v.size // 2])

    bb = [median(face_o[:, ch]) - k * median(face_c[:, ch]) for ch in range(3)]
    fill = tuple(min(1.0, max(0.0, v / alpha)) for v in bb)
    outline_px = pa[is_outline]
    share = outline_px.shape[0] / (outline_px.shape[0] + face_o.shape[0])
    dark, ratio = None, 0.0
    if share > 0.08:
        dark = (*(median(outline_px[:, ch]) for ch in range(3)), 1.0)
        ratio = min(0.12, max(0.03, 0.1 * share / max(0.05, 2 * (1 - share))))
    return (*fill, 1.0), alpha, dark, ratio


def sfx_style(ink: InkShape, sfx_font: str, soft_font: str) -> Style:
    """The original's own colour; a white outline when it had one; a heavy face for saturated
    action SFX and a handwritten one for grey/black soft sounds."""
    font = sfx_font if ink.saturated else soft_font
    jitter = SFX_ACTION_JITTER if ink.saturated else SFX_SOFT_JITTER
    if ink.fill_alpha < 1:
        return Style(
            font,
            (*ink.fill[:3], ink.fill_alpha),
            ink.outline,
            0.0 if ink.outline is None else ink.outline_ratio,
            jitter,
        )
    if ink.light_text:
        return Style(font, ink.fill, DARK, 0.08, jitter)
    return Style(font, ink.fill, WHITE if ink.outlined else None, 0.1, jitter)


def is_stacked(region, text: str) -> bool:
    """A repeated SFX drawn as stacked words (문질 / 문질): staggered lines, not one tilted line."""
    source_lines = len([s for s in (region.source_text or "").split("\n") if s])
    return " " in text and (source_lines >= 2 or " " in (region.sfx_reading or ""))


def sfx_layout(
    setter: Typesetter, text: str, ink: InkShape, style: Style, source_length: int | None, vertical: bool
) -> Layout:
    """The text set in the box spanned by the original lettering, turned to its angle."""
    if vertical:
        return _vertical(setter, text, ink, style, source_length)
    if not setter.verbatim:
        text = text.replace("……", "…")
    parts = [p for p in text.split("\n") if p]
    longest = max((len([c for c in p if not c.isspace()]) for p in parts), default=1)
    stretch = 1.5 if source_length is None else min(1.5, max(1.05, 1.05 * longest / max(1, source_length)))
    local = Rect(
        ink.cx - ink.length * stretch / 2, ink.cy - ink.thickness * 0.6, ink.length * stretch, ink.thickness * 1.2
    )
    line_count = max(1, len(parts))
    wide = replace(setter, max_font_size=max(setter.max_font_size, SFX_MAX_FONT_SIZE))
    wide._widths = setter._widths
    ceiling = ink.thickness * 1.1 / line_count
    if line_count == 1 and text:
        unit = max(1.0, wide.width(text, 100, style)) / 100
        size = max(setter.min_font_size, min(ceiling, wide.max_font_size, local.w / unit))
        result = wide.layout_fixed(text, local.inset(-size, 0), style, size)
        result.area = local
    else:
        result = wide.layout(text, local, style, ceiling=ceiling)
    result.rotation = ink.angle
    if len(result.lines) > 1:
        result.stagger = result.font_size * 0.6
    return result


def _vertical(setter: Typesetter, text: str, ink: InkShape, style: Style, source_length: int | None) -> Layout:
    """Upright characters stacked down the column the original occupies (푸 over 득)."""
    count = max(1, len([p for p in text.split("\n") if p]))
    tall, wide = max(ink.length, ink.thickness), min(ink.length, ink.thickness)
    stretch = 1.2 if source_length is None else min(1.5, max(1.05, 1.05 * count / max(1, source_length)))
    height = tall * stretch
    area = Rect(ink.cx - wide * 0.6, ink.cy - height / 2, wide * 1.2, height)
    column = replace(setter, max_font_size=max(setter.max_font_size, SFX_MAX_FONT_SIZE), line_spacing=1.05)
    column._widths = setter._widths
    size = min(wide * 1.1, height / count / column.line_spacing)
    result = column.layout(text, area, style, ceiling=size)
    result.rotation = 0.0
    result.stagger = 0.0
    return result
