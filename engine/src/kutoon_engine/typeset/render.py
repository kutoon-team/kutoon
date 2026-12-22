"""Drawing lettering with Skia, and rendering a slice of the strip (M5 P2).

A port of EngineKit's `Typesetter.draw` / `SliceRenderer.render`: the same vertical centring on
the ink of a CJK character, outline under the face, see-through faces, the same deterministic
hand-drawn jitter, rotation and stagger. Coordinates are strip pixels, y down.
"""

from __future__ import annotations

import math

import numpy as np
import skia

from kutoon_engine.review.geometry import apply_homography, rect_corners
from kutoon_engine.schemas import ReviewRegion, TypesetDefaults
from kutoon_engine.typeset import vertical as vt
from kutoon_engine.typeset.fonts import FONTS
from kutoon_engine.typeset.layout import Layout, Typesetter, text_frame
from kutoon_engine.typeset.lettering import Fonts, LetteringCache, SliceImages, letter

_MASK = (1 << 64) - 1


def _color(c: tuple[float, float, float, float]) -> int:
    r, g, b, a = (max(0, min(255, round(v * 255))) for v in c)
    return skia.Color(r, g, b, a)


def _ink_middle(font: skia.Font) -> float:
    """Height of a CJK character's ink centre above the baseline (the Swift `inkMiddle`)."""
    glyphs = font.textToGlyphs("国")
    bounds = font.getBounds(glyphs)[0] if len(glyphs) else skia.Rect.MakeEmpty()
    if bounds.isEmpty():
        metrics = font.getMetrics()
        return (-metrics.fAscent - metrics.fDescent) / 2
    return -bounds.centerY()


def _noise(seed: int, k: int) -> float:
    """-1…1 from splitmix64, as the Swift renderer (same jitter on every render and in the export)."""
    z = (seed + k * 0x9E3779B97F4A7C15) & _MASK
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK
    z ^= z >> 31
    return (z % 20001) / 10000 - 1


def _draw_runs(canvas: skia.Canvas, runs, x: float, paint: skia.Paint) -> None:
    for font, run in runs:
        canvas.drawString(run, x, 0, font, paint)
        x += font.measureText(run)


def _draw_line(canvas: skia.Canvas, text: str, layout: Layout) -> None:
    """Outline then face of one line at the local origin (baseline), y down."""
    style, size = layout.style, layout.font_size
    runs = FONTS.runs(style.font_name, size, text)
    see_through = style.stroke is not None and style.fill[3] < 1
    if style.stroke is not None and style.stroke_ratio > 0:
        stroke = skia.Paint(AntiAlias=True, Color=_color(style.stroke), Style=skia.Paint.kStroke_Style)
        stroke.setStrokeWidth(size * style.stroke_ratio * 2)  # half lies under the fill
        stroke.setStrokeJoin(skia.Paint.kRound_Join)
        _draw_runs(canvas, runs, 0, stroke)
    fill = skia.Paint(AntiAlias=True, Color=_color(style.fill))
    if see_through:
        fill.setBlendMode(skia.BlendMode.kSrc)  # the face replaces the outline's inner half
    _draw_runs(canvas, runs, 0, fill)


def _draw_jittered(canvas: skia.Canvas, text: str, line: int, layout: Layout, ink_middle: float) -> None:
    """Character by character, each turned, scaled and nudged around its own centre."""
    size, j = layout.font_size, layout.style.jitter
    x = 0.0
    for i, ch in enumerate(text):
        w = FONTS.measure(layout.style.font_name, size, ch)
        if not ch.isspace():
            seed = ((line * 7919 + i * 104729) & _MASK) + (ord(ch) * 31)
            seed &= _MASK
            canvas.save()
            canvas.translate(
                x + w / 2 + _noise(seed, 1) * size * 0.03 * j, -(ink_middle + _noise(seed, 2) * size * 0.07 * j)
            )
            canvas.rotate(-math.degrees(_noise(seed, 3) * math.pi / 180 * 9 * j))
            scale = 1 + _noise(seed, 4) * 0.12 * j
            canvas.scale(scale, scale)
            canvas.translate(-w / 2, ink_middle)
            _draw_line(canvas, ch, layout)
            canvas.restore()
        x += w


def _draw_columns(canvas: skia.Canvas, layout: Layout, ink_middle: float) -> None:
    """竖排: each column's cells stacked downwards, columns right to left (`typeset.vertical`)."""
    size = layout.font_size
    see_through = layout.style.stroke is not None and layout.style.fill[3] < 1
    for index, column in enumerate(layout.lines):
        cx = vt.column_x(layout, index)
        y = vt.column_top(layout, index)
        if see_through:
            canvas.saveLayer()
        for cell in vt.cells(column):
            step = vt.advance(cell, size)
            w = FONTS.measure(layout.style.font_name, size, cell)
            canvas.save()
            canvas.translate(cx, y + step / 2)
            if cell in vt.TURNED:
                canvas.rotate(90)
            elif cell in vt.CORNER:
                canvas.translate(size * 0.5, -size * 0.5)
            elif w > size * 0.95:  # two marks in one cell
                canvas.scale(size * 0.95 / w, 1)
            canvas.translate(-w / 2, ink_middle)
            _draw_line(canvas, cell, layout)
            canvas.restore()
            y += step
        if see_through:
            canvas.restore()


def draw(canvas: skia.Canvas, layout: Layout) -> None:
    """Draws a layout into a canvas whose user space is strip pixels, y down."""
    size = layout.font_size
    total = len(layout.lines) * layout.line_height
    baseline = layout.area.mid_y - total / 2
    ink_middle = _ink_middle(FONTS.font(layout.style.font_name, size))
    canvas.save()
    if layout.warp is not None:
        canvas.concat(skia.Matrix.MakeAll(*(float(v) for v in layout.warp.reshape(-1))))
    if layout.rotation:
        canvas.translate(layout.area.mid_x, layout.area.mid_y)
        canvas.rotate(math.degrees(layout.rotation))
        canvas.translate(-layout.area.mid_x, -layout.area.mid_y)
    if layout.vertical:
        _draw_columns(canvas, layout, ink_middle)
        canvas.restore()
        return
    n = len(layout.lines)
    for index, text in enumerate(layout.lines):
        w = FONTS.measure(layout.style.font_name, size, text)
        centers = layout.line_centers
        centre = centers[index] if centers and index < len(centers) else layout.area.mid_x
        x = centre - w / 2 + layout.stagger * (index - (n - 1) / 2)
        if layout.align == "left":
            x = layout.area.x
        elif layout.align == "right":
            x = layout.area.max_x - w
        y = baseline + layout.line_height / 2 + ink_middle
        canvas.save()
        canvas.translate(x, y)
        see_through = layout.style.stroke is not None and layout.style.fill[3] < 1
        if see_through:
            canvas.saveLayer()
        if layout.style.jitter > 0:
            _draw_jittered(canvas, text, index, layout, ink_middle)
        else:
            _draw_line(canvas, text, layout)
        if see_through:
            canvas.restore()
        canvas.restore()
        baseline += layout.line_height
    canvas.restore()


def reach(drawn: Layout) -> tuple[float, float]:
    """Strip rows a layout may draw on (margin for rotation, outlines and offsets)."""
    top = drawn.area.y - 2 * drawn.font_size
    bottom = drawn.area.max_y + 2 * drawn.font_size + len(drawn.lines) * drawn.line_height
    if drawn.warp is None:
        return top, bottom
    pad = 2 * drawn.font_size
    corners = apply_homography(drawn.warp, rect_corners(drawn.area.x - pad, top, drawn.area.max_x + pad, bottom))
    return min(y for _, y in corners), max(y for _, y in corners)


def render_slice(
    s: SliceImages,
    regions: list[ReviewRegion],
    strip_width: float,
    slices: list[SliceImages] | None = None,
    defaults: TypesetDefaults | None = None,
    fonts: Fonts | None = None,
    setter: Typesetter | None = None,
    lettering: dict | None = None,
    rows: tuple[int, int] | None = None,
    cache: LetteringCache | None = None,
) -> np.ndarray:
    """The clean slice with every translation that reaches it drawn on (RGB, native pixels).

    `rows` renders only that band of native rows (a preview while dragging). A region across a seam
    is drawn in both slices; each clips to its own bounds, so the halves meet exactly. `lettering`
    receives what was drawn per region id.
    """
    height = s.clean.shape[0]
    r0, r1 = (0, height) if rows is None else (max(0, rows[0]), min(height, rows[1]))
    band = s.clean[r0:r1, :, :3]
    rgba = np.dstack([band, np.full(band.shape[:2], 255, np.uint8)])
    surface = skia.Surface(np.ascontiguousarray(rgba), colorType=skia.kRGBA_8888_ColorType)
    band_top, band_bottom = s.offset_y + r0 * s.scale, s.offset_y + r1 * s.scale
    with surface as canvas:
        canvas.scale(1 / s.scale, 1 / s.scale)
        canvas.translate(0, -band_top)
        top, bottom = s.offset_y, s.offset_y + s.strip_height
        for region in regions:
            area, _shape = text_frame(region)
            if area.max_y <= top or area.y >= bottom:
                continue
            drawn = letter(region, s, strip_width, defaults, fonts, setter, slices, cache)
            if drawn is None:
                continue
            # Skip what cannot reach this band (margin for rotation, outlines and offsets).
            reach_top, reach_bottom = reach(drawn)
            if reach_bottom <= band_top or reach_top >= band_bottom:
                continue
            draw(canvas, drawn)
            if lettering is not None:
                lettering[region.id] = drawn
    image = surface.makeImageSnapshot()
    return np.asarray(image.toarray(colorType=skia.kRGBA_8888_ColorType))[..., :3].copy()
