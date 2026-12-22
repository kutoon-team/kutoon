"""One region's lettering: the automatic layout, then the person's manual adjustments on top
(M5 P2, port of EngineKit's `SliceRenderer.lettering`).

Manual settings are applied exactly as given (size, fixed lines, wrap width, rotation, offset,
colours): the automatic part never second-guesses them.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, replace

import numpy as np
from PIL import Image

from kutoon_engine.schemas import CategoryDefaults, ReviewRegion, TypesetDefaults, TypesetStyle
from kutoon_engine.typeset import bubble as bl
from kutoon_engine.typeset import vertical as vt
from kutoon_engine.typeset.layout import (
    BUBBLE_SIZE_RATIO,
    DIALOGUE_SIZE_RATIO,
    ELLIPSE,
    Layout,
    Rect,
    Style,
    Typesetter,
    font_ceiling,
    is_sfx,
    text_frame,
)
from kutoon_engine.typeset.styles import custom_punctuation, punctuate, sheet, style_of
from kutoon_engine.typeset.warp import straightened, warp_of

BLACK = (0.08, 0.08, 0.08, 1.0)
WHITE = (1.0, 1.0, 1.0, 1.0)

DIALOGUE_FONT = "PingFangSC-Regular"
SFX_FONT = "STKaitiSC-Black"
SFX_SOFT_FONT = "HanziPenSC-W5"


@dataclass(frozen=True)
class Fonts:
    dialogue: str = DIALOGUE_FONT
    sfx: str = SFX_FONT
    sfx_soft: str = SFX_SOFT_FONT


@dataclass(frozen=True)
class SliceImages:
    """One slice of the strip: its native pixels and where it sits in the strip."""

    file: str
    clean: np.ndarray  # RGB uint8, native size
    original: np.ndarray | None
    scale: float  # strip pixels per native pixel
    offset_y: float  # strip y of the slice's top
    strip_height: float


def color(hex_: str | None) -> tuple[float, float, float, float] | None:
    if not hex_ or len(hex_) != 7 or not hex_.startswith("#"):
        return None
    v = int(hex_[1:], 16)
    return ((v >> 16) & 0xFF) / 255, ((v >> 8) & 0xFF) / 255, (v & 0xFF) / 255, 1.0


def hex_color(c: tuple[float, ...]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(int(v * 255 + 0.5) for v in c[:3]))


def category(region: ReviewRegion) -> str:
    if is_sfx(region):
        return "sfx"
    return "dialogue" if region.kind.value == "bubble" else "caption"


def effective(defaults: TypesetDefaults, region: ReviewRegion) -> TypesetStyle:
    """The region's manual style with its lettering style, then the work's older per-kind values,
    filled in where it has none."""
    d: CategoryDefaults = getattr(defaults, category(region))
    st = style_of(defaults, region)
    style = region.typeset or TypesetStyle()

    def first(*values):
        return next((v for v in values if v is not None), None)

    # An SFX's style font is its fallback (art styles come first): applied in `_sfx_automatic`.
    font = style.font if is_sfx(region) else first(style.font, st.font)
    return style.model_copy(
        update={
            "font": font,
            "color": first(style.color, st.color),
            "stroke_color": first(style.stroke_color, st.stroke_color, d.stroke_color),
            "stroke_width": first(style.stroke_width, st.stroke_width, d.stroke_width),
            "line_spacing": first(style.line_spacing, st.line_spacing, d.line_spacing),
            "jitter": first(style.jitter, st.jitter),
        }
    )


def fixed_lines(style: TypesetStyle, text: str) -> list[str] | None:
    """The hand-set lines, while they still spell `text` and respect its own line breaks."""
    if not style.lines:
        return None

    def squash(s: str) -> str:
        return "".join(c for c in s if not c.isspace())

    if squash("".join(style.lines)) != squash(text):
        return None
    ends, count = set(), 0
    for line in style.lines:
        count += len(squash(line))
        ends.add(count)
    count = 0
    for paragraph in (p for p in text.split("\n") if p):
        count += len(squash(paragraph))
        if count not in ends:
            return None
    return list(style.lines)


# -- sampling the clean / original slice ------------------------------------------------------


def _native(rect: Rect, s: SliceImages, image: np.ndarray) -> tuple[int, int, int, int] | None:
    h, w = image.shape[:2]
    x0, y0 = rect.x / s.scale, (rect.y - s.offset_y) / s.scale
    x1, y1 = rect.max_x / s.scale, (rect.max_y - s.offset_y) / s.scale
    x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(float(w), x1), min(float(h), y1)
    if x1 - x0 < 1 or y1 - y0 < 1:
        return None
    return math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1)


def _sample(image: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """RGB of a crop, downsampled to at most 48×48 (as the Swift renderer samples)."""
    x0, y0, x1, y1 = box
    crop = np.ascontiguousarray(image[y0:y1, x0:x1, :3])
    w, h = min(48, crop.shape[1]), min(48, crop.shape[0])
    return np.asarray(Image.fromarray(crop).resize((w, h), Image.HAMMING), dtype=np.float64)


def luminance(s: SliceImages, rect: Rect) -> float:
    box = _native(rect, s, s.clean)
    if box is None:
        return 1.0
    px = _sample(s.clean, box)
    return float((0.2126 * px[..., 0] + 0.7152 * px[..., 1] + 0.0722 * px[..., 2]).mean() / 255)


def ink_color(s: SliceImages, rect: Rect) -> tuple[float, float, float, float] | None:
    """The dominant saturated colour of the original lettering, or None for black/white text."""
    if s.original is None:
        return None
    box = _native(rect, s, s.original)
    if box is None:
        return None
    px = _sample(s.original, box).reshape(-1, 3)
    mx, mn = px.max(axis=1), px.min(axis=1)
    sat = (mx > 40) & ((mx - mn) / np.maximum(mx, 1e-9) > 0.45)
    if sat.sum() <= px.shape[0] * 0.04:
        return None
    r, g, b = px[sat].mean(axis=0) / 255
    return float(r), float(g), float(b), 1.0


def style_for(region: ReviewRegion, background: float, sfx_color, fonts: Fonts) -> Style:
    """Black on light bubbles; free text and SFX get a contrasting stroke against the artwork."""
    if region.kind.value == "bubble" and not is_sfx(region):
        return Style(fonts.dialogue, BLACK if background > 0.5 else WHITE)
    if is_sfx(region) and sfx_color is not None:
        return Style(fonts.sfx, sfx_color, WHITE, 0.09)
    if background > 0.5:
        return Style(fonts.dialogue, BLACK, WHITE, 0.08)
    return Style(fonts.dialogue, WHITE, BLACK, 0.08)


def dialogue_cap(region: ReviewRegion, defaults: TypesetDefaults, strip_width: float) -> float:
    """Largest dialogue size in a bubble: the style's or the work's ratio if set, else 6% of the
    width but never above the original lettering."""
    st = style_of(defaults, region)
    if st.size_max is not None:
        return strip_width * st.size_max
    if defaults.dialogue.size_ratio is not None:
        return strip_width * defaults.dialogue.size_ratio
    return min(strip_width * BUBBLE_SIZE_RATIO, font_ceiling(region))


# -- the region ---------------------------------------------------------------------------------


def automatic(
    region: ReviewRegion,
    text: str,
    s: SliceImages,
    manual: TypesetStyle,
    setter: Typesetter,
    defaults: TypesetDefaults,
    strip_width: float,
    fonts: Fonts,
    plain: bool = False,
) -> Layout | None:
    """The automatic layout of a dialogue or caption region (SFX: see `typeset.sfx`). `plain`: the
    box is a straightened frame, not where the page's bubble is, so the bubble is not traced."""
    st = style_of(defaults, region)
    if manual.size is None and st.size_mode == "fixed" and st.size_fixed is not None:
        manual = manual.model_copy(update={"size": round(strip_width * st.size_fixed, 1)})
    if st.size_min is not None:
        setter = replace(setter, min_font_size=strip_width * st.size_min)
    area, shape = text_frame(region)
    if wants_vertical(region, defaults, manual):
        return _automatic_vertical(region, text, s, manual, setter, defaults, strip_width, fonts, st, plain)
    lum = luminance(s, area)
    sfx_color = ink_color(s, area)
    style = style_for(region, lum, sfx_color, fonts)
    if manual.font:
        style = replace(style, font_name=manual.font)
    if manual.line_spacing is not None:
        setter = setter.with_spacing(manual.line_spacing)
    top, bottom = s.offset_y, s.offset_y + s.strip_height
    if not plain and region.kind.value == "bubble" and not is_sfx(region) and region.bubble_box is not None:
        bubble = Rect.from_box(region.bubble_box)
        if bubble.y >= top and bubble.max_y <= bottom:
            seed_box = Rect.from_box(region.text_box) if region.text_box is not None else bubble
            mask = bl.detect_mask(s.clean, s.scale, s.offset_y, bubble, (seed_box.mid_x, seed_box.mid_y))
            if mask is not None:
                cap = manual.size if manual.size is not None else dialogue_cap(region, defaults, strip_width)
                fitted = bl.layout_in_bubble(setter, text, mask, style, cap, exact_size=manual.size is not None)
                if fitted is not None:
                    return fitted
    if manual.size is not None:
        return setter.layout_fixed(text, area, style, manual.size, shape=shape)
    ceiling = font_ceiling(region)
    if shape == ELLIPSE:
        ceiling = min(strip_width * DIALOGUE_SIZE_RATIO, ceiling)
    if st.size_max is not None:
        ceiling = min(ceiling, strip_width * st.size_max)
    return setter.layout(text, area, style, shape=shape, ceiling=ceiling)


VERTICAL_ASPECT = 1.1  # 竖排 by itself (writing "auto"): a box this much taller than wide


def wants_vertical(region: ReviewRegion, defaults: TypesetDefaults, manual: TypesetStyle) -> bool:
    """竖排 for this dialogue or caption: set by hand, else the work's writing (by itself: tall boxes)."""
    if is_sfx(region):
        return False
    if manual.direction in ("vertical", "horizontal"):
        return manual.direction == "vertical"
    mode = defaults.writing or "horizontal"
    if mode != "auto":
        return mode == "vertical"
    box = Rect.from_box(region.bubble_box if region.kind.value == "bubble" and region.bubble_box else region.text_box)
    return box.h > box.w * VERTICAL_ASPECT


def _automatic_vertical(
    region: ReviewRegion,
    text: str,
    s: SliceImages,
    manual: TypesetStyle,
    setter: Typesetter,
    defaults: TypesetDefaults,
    strip_width: float,
    fonts: Fonts,
    st,
    plain: bool,
) -> Layout | None:
    """The automatic 竖排 layout: the horizontal fitting in the turned frame (`typeset.vertical`)."""
    area, shape = text_frame(region)
    style = style_for(region, luminance(s, area), ink_color(s, area), fonts)
    if manual.font:
        style = replace(style, font_name=manual.font)
    work = vt.vertical_setter(setter)
    if manual.line_spacing is not None:
        work = work.with_spacing(manual.line_spacing)
    top, bottom = s.offset_y, s.offset_y + s.strip_height
    if not plain and region.kind.value == "bubble" and region.bubble_box is not None:
        bubble = Rect.from_box(region.bubble_box)
        if bubble.y >= top and bubble.max_y <= bottom:
            seed_box = Rect.from_box(region.text_box) if region.text_box is not None else bubble
            mask = bl.detect_mask(s.clean, s.scale, s.offset_y, bubble, (seed_box.mid_x, seed_box.mid_y))
            if mask is not None:
                cap = manual.size if manual.size is not None else dialogue_cap(region, defaults, strip_width)
                fitted = bl.layout_in_bubble(
                    work, text, vt.turned_mask(mask), style, cap, exact_size=manual.size is not None
                )
                if fitted is not None:
                    return vt.upright(fitted)
    frame = vt.turned(area)
    if manual.size is not None:
        return vt.upright(work.layout_fixed(text, frame, style, manual.size, shape=shape))
    ceiling = font_ceiling(region)
    if region.kind.value != "bubble" and region.text_box is not None:
        ceiling = Rect.from_box(region.text_box).w * 0.95  # one column at most as wide as the box
    if shape == ELLIPSE:
        ceiling = min(strip_width * DIALOGUE_SIZE_RATIO, ceiling)
    if st.size_max is not None:
        ceiling = min(ceiling, strip_width * st.size_max)
    return vt.upright(work.layout(text, frame, style, shape=shape, ceiling=ceiling))


def apply_manual(result: Layout, region: ReviewRegion, text: str, manual: TypesetStyle, setter: Typesetter) -> Layout:
    """The person's adjustments, applied exactly as set."""
    result = replace(result)
    fill = result.style.fill
    alpha = manual.opacity if manual.opacity is not None else fill[3]
    picked = color(manual.color)
    if picked is not None:
        fill = picked
    style = replace(result.style, fill=(*fill[:3], alpha))
    if manual.stroke_color is not None:
        style = replace(style, stroke=None if manual.stroke_color == "none" else color(manual.stroke_color))
        if style.stroke is not None and style.stroke_ratio == 0:
            style = replace(style, stroke_ratio=0.08)
    if manual.stroke_width is not None:
        style = replace(style, stroke_ratio=manual.stroke_width)
        if manual.stroke_width > 0 and style.stroke is None and manual.stroke_color is None:
            style = replace(style, stroke=WHITE)
    result.style = style
    lines = fixed_lines(manual, text)
    if manual.width is not None and lines is None:
        size = manual.size if manual.size is not None else result.font_size
        spacing = (
            manual.line_spacing if manual.line_spacing is not None else result.line_height / max(result.font_size, 1)
        )
        if result.vertical:  # the width set by hand is the columns' length
            frame = Rect(result.area.mid_y - manual.width / 2, -result.area.max_x, manual.width, 1e6)
            wrapped = vt.vertical_setter(setter).layout_fixed(text, frame, result.style, size, line_spacing=spacing)
        else:
            frame = Rect(result.area.mid_x - manual.width / 2, result.area.y, manual.width, 1e6)
            wrapped = setter.layout_fixed(text, frame, result.style, size, line_spacing=spacing)
        result.lines, result.font_size, result.line_height = wrapped.lines, size, size * spacing
        result.line_centers = None
        result.stagger = result.stagger if len(result.lines) > 1 else 0.0
    if lines is not None and manual.size is not None:
        result.lines = lines
        result.font_size = manual.size
        spacing = manual.line_spacing if manual.line_spacing is not None else setter.line_spacing
        result.line_height = manual.size * spacing
        if result.line_centers:
            mid = sum(result.line_centers) / len(result.line_centers)
            if result.vertical:
                result.area = result.area.offset(0, mid - result.area.mid_y)
            else:
                result.area = result.area.offset(mid - result.area.mid_x, 0)
        result.line_centers = None
        result.stagger = result.stagger if len(lines) > 1 else 0.0
    if manual.jitter is not None:
        result.style = replace(result.style, jitter=manual.jitter)
    if manual.rotation is not None:
        result.rotation = manual.rotation * math.pi / 180
    if manual.offset_x is not None or manual.offset_y is not None:
        result.area = result.area.offset(manual.offset_x or 0, manual.offset_y or 0)
        # Per-line centres (irregular bubble) move with it: x for lines, y for columns.
        along = manual.offset_y if result.vertical else manual.offset_x
        if result.line_centers and along:
            result.line_centers = [c + along for c in result.line_centers]
    return result


def _sfx_ink(region: ReviewRegion, text: str, s: SliceImages, slices: list[SliceImages], direction: str | None):
    """The SFX ink in its text box: measured in the slice, or across a seam on the parts of every
    slice it spans stitched together (so both slices letter it the same way)."""
    from kutoon_engine.typeset import sfx

    box = Rect.from_box(region.text_box)
    level = sfx.is_stacked(region, text) or direction == "horizontal"
    steep = direction == "rotated"
    top, bottom = s.offset_y, s.offset_y + s.strip_height
    if box.y >= top and box.max_y <= bottom:
        native = _native(box, s, s.original)
        if native is None:
            return None
        return sfx.ink_shape(
            s.original, s.clean, native, lambda x, y: (x * s.scale, s.offset_y + y * s.scale, s.scale), level, steep
        )
    x0, y0 = math.floor(box.x), math.floor(box.y)
    w, h = math.ceil(box.max_x) - x0, math.ceil(box.max_y) - y0
    if w <= 0 or h <= 0:
        return None
    stitched_o = np.zeros((h, w, 3), np.uint8)
    stitched_c = np.zeros((h, w, 3), np.uint8)
    for part in slices:
        p_top, p_bottom = part.offset_y, part.offset_y + part.strip_height
        if p_bottom <= y0 or p_top >= y0 + h:
            continue
        if part.original is None:
            return None
        sw = round(part.clean.shape[1] * part.scale)
        for src, dst in ((part.original, stitched_o), (part.clean, stitched_c)):
            page = np.asarray(Image.fromarray(src[..., :3]).resize((sw, round(part.strip_height)), Image.HAMMING))
            a, b = max(y0, round(p_top)), min(y0 + h, round(p_bottom))
            dst[a - y0 : b - y0] = page[a - round(p_top) : b - round(p_top), x0 : x0 + w][: b - a, :w]
    return sfx.ink_shape(stitched_o, stitched_c, (0, 0, w, h), lambda x, y: (x0 + x, y0 + y, 1.0), level, steep)


def _sfx_automatic(
    region: ReviewRegion,
    text: str,
    s: SliceImages,
    slices: list[SliceImages],
    manual: TypesetStyle,
    setter: Typesetter,
    fonts: Fonts,
    defaults: TypesetDefaults | None = None,
    strip_width: float = 0.0,
) -> Layout | None:
    """An SFX lettered like the original (angle, extent, colour), or None without its ink."""
    from kutoon_engine.typeset import sfx

    if s.original is None or region.text_box is None:
        return None
    direction = manual.direction or region.sfx_direction  # "horizontal" | "vertical" | "rotated"
    ink = _sfx_ink(region, text, s, slices, direction)
    if ink is None:
        return None
    if direction == "vertical":  # the column is the detected box (tight around the letters)
        box = Rect.from_box(region.text_box)
        ink = replace(ink, cx=box.mid_x, cy=box.mid_y, length=box.h, thickness=box.w)
    defaults = defaults or TypesetDefaults()
    styles = sheet(defaults)
    action, soft = style_of(defaults, region), style_of(defaults, region, soft=True)
    if region.style and region.style in styles:  # a style set on the region decides both
        action = soft = styles[region.style]
    style = sfx.sfx_style(ink, action.font or fonts.sfx, soft.font or fonts.sfx_soft)
    st = action if ink.saturated else soft
    art = None
    if st.art_mode == "auto" and (st.arts is None or region.sfx_style in st.arts):
        art = sfx.art_style(region.sfx_style)
    if art is not None:
        style = replace(style, font_name=art.font, jitter=art.jitter)
    elif st.art_mode == "fixed" and st.font:
        style = replace(style, font_name=st.font)
    if st.jitter is not None:
        style = replace(style, jitter=st.jitter)
    if manual.size is None and st.size_mode == "fixed" and st.size_fixed is not None and strip_width:
        manual = manual.model_copy(update={"size": round(strip_width * st.size_fixed, 1)})
    if manual.font:
        style = replace(style, font_name=manual.font)
    vertical = direction == "vertical"
    if vertical:
        lines = "\n".join(c for c in text if not c.isspace())
    elif sfx.is_stacked(region, text) and not region.translation_edited:
        lines = text.replace(" ", "\n")
    else:
        lines = text
    syllables = sum(1 for c in (region.sfx_reading or region.source_text or "") if "\uac00" <= c <= "\ud7a3")
    per_line = syllables if vertical else syllables // max(1, len([p for p in lines.split("\n") if p]))
    result = sfx.sfx_layout(setter, lines, ink, style, per_line if per_line > 0 else None, vertical)
    if manual.size is not None:
        rotation, stagger = result.rotation, result.stagger
        result = setter.layout_fixed(lines, result.area, style, manual.size, line_spacing=manual.line_spacing)
        result.rotation = rotation
        result.stagger = stagger if len(result.lines) > 1 else 0.0
    return result


class LetteringCache:
    """Automatic layouts by everything they depend on, so dragging, turning or recolouring a text
    re-renders at once: the slow part (bubble outline, SFX measured on the original, size search,
    30–270 ms) does not depend on where the text was moved, its angle or colour.

    Keyed on the images' identity: a new clean image (re-erase) comes with new arrays."""

    def __init__(self, limit: int = 800) -> None:
        self._lock = threading.Lock()
        self._store: dict[tuple, Layout] = {}
        self._limit = limit

    def get(self, key: tuple) -> Layout | None:
        with self._lock:
            return self._store.get(key)

    def put(self, key: tuple, layout: Layout) -> None:
        with self._lock:
            if len(self._store) >= self._limit:
                self._store.clear()
            self._store[key] = layout


def _auto_key(
    region: ReviewRegion,
    text: str,
    s: SliceImages,
    manual: TypesetStyle,
    strip_width: float,
    fonts: Fonts,
    defaults: TypesetDefaults,
) -> tuple:
    """What the automatic layout reads: the region (its typeset reduced to font, size, direction and
    line spacing), the text, the slice's images, the fonts and the work's defaults."""
    auto = manual.model_dump(include={"font", "size", "direction", "line_spacing"})
    return (
        region.model_dump_json(exclude={"typeset"}),
        tuple(sorted(auto.items())),
        text,
        s.file,
        s.offset_y,
        id(s.clean),
        id(s.original),
        strip_width,
        fonts,
        defaults.model_dump_json(),
    )


def letter(
    region: ReviewRegion,
    s: SliceImages,
    strip_width: float,
    defaults: TypesetDefaults | None = None,
    fonts: Fonts | None = None,
    setter: Typesetter | None = None,
    slices: list[SliceImages] | None = None,
    cache: LetteringCache | None = None,
) -> Layout | None:
    """The lettering drawn for `region` in slice `s` (every slice of the strip in `slices`, for an
    SFX that crosses a seam), or None when there is nothing to draw. A turned or distorted box is
    lettered straightened, then mapped onto it (`typeset.warp`)."""
    if region.quad is not None:
        flat = straightened(region)
        result = _letter(flat, s, strip_width, defaults, fonts, setter, slices, cache, plain=True)
        if result is not None:
            result.warp = warp_of(region)
        return result
    return _letter(region, s, strip_width, defaults, fonts, setter, slices, cache)


def _letter(
    region: ReviewRegion,
    s: SliceImages,
    strip_width: float,
    defaults: TypesetDefaults | None,
    fonts: Fonts | None,
    setter: Typesetter | None,
    slices: list[SliceImages] | None,
    cache: LetteringCache | None,
    plain: bool = False,
) -> Layout | None:
    shown = region.translation if region.translation is not None else region.draft_text
    defaults = defaults or TypesetDefaults()
    text = punctuate((shown or "").strip(), defaults.rules)
    if not text:
        return None
    fonts = fonts or Fonts()
    manual = effective(defaults, region)
    base = setter or Typesetter()
    base = replace(base, verbatim=region.translation_edited, punctuated=custom_punctuation(defaults.rules))
    work = base if manual.line_spacing is None else base.with_spacing(manual.line_spacing)
    key = (*_auto_key(region, text, s, manual, strip_width, fonts, defaults), plain) if cache is not None else None
    result = cache.get(key) if cache is not None else None
    if result is None:
        if is_sfx(region):
            result = _sfx_automatic(region, text, s, slices or [s], manual, base, fonts, defaults, strip_width)
        if result is None:
            result = automatic(region, text, s, manual, base, defaults, strip_width, fonts, plain)
        if result is None:
            return None
        if cache is not None:
            cache.put(key, result)
    result = apply_manual(result, region, text, manual, work)
    align = style_of(defaults, region).align
    if align and align != "center" and not is_sfx(region):
        result.align = align
    return result
