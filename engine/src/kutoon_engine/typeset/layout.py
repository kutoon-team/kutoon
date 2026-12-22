"""Font size and line breaks for a translation in a region (M5 P2).

A port of EngineKit's `Typesetter` fitting (rectangles, inscribed ellipses, fixed sizes) with the
same constants; geometry is in strip pixels, y down.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any

from kutoon_engine.typeset import text as tx
from kutoon_engine.typeset.fonts import FONTS


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    @classmethod
    def from_box(cls, box) -> Rect:
        x0, y0, x1, y1 = box
        return cls(x0, y0, x1 - x0, y1 - y0)

    @property
    def mid_x(self) -> float:
        return self.x + self.w / 2

    @property
    def mid_y(self) -> float:
        return self.y + self.h / 2

    @property
    def max_x(self) -> float:
        return self.x + self.w

    @property
    def max_y(self) -> float:
        return self.y + self.h

    def inset(self, dx: float, dy: float) -> Rect:
        return Rect(self.x + dx, self.y + dy, self.w - 2 * dx, self.h - 2 * dy)

    def offset(self, dx: float, dy: float) -> Rect:
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def union(self, other: Rect) -> Rect:
        x0, y0 = min(self.x, other.x), min(self.y, other.y)
        return Rect(x0, y0, max(self.max_x, other.max_x) - x0, max(self.max_y, other.max_y) - y0)

    def intersection(self, other: Rect) -> Rect:
        x0, y0 = max(self.x, other.x), max(self.y, other.y)
        return Rect(x0, y0, max(0.0, min(self.max_x, other.max_x) - x0), max(0.0, min(self.max_y, other.max_y) - y0))


@dataclass(frozen=True)
class Style:
    font_name: str
    fill: tuple[float, float, float, float]  # RGBA 0…1
    stroke: tuple[float, float, float, float] | None = None
    stroke_ratio: float = 0.0  # stroke width / font size
    jitter: float = 0.0  # hand-drawn feel 0…1


@dataclass
class Layout:
    area: Rect
    font_size: float
    lines: list[str]
    style: Style
    line_height: float
    rotation: float = 0.0  # radians around the area's centre, clockwise on screen
    stagger: float = 0.0  # successive lines shifted sideways
    line_centers: list[float] | None = None  # per-line centres (strip x) in an irregular bubble
    align: str = "center"  # "left" / "right": lines flush with the area's edge (a style's choice)
    warp: Any = None  # 3×3 projective map (numpy) onto a turned or distorted box; None: upright
    vertical: bool = False  # 竖排: lines are columns, right to left; line_centers their middles' y


RECT, ELLIPSE = "rect", "ellipse"

BUBBLE_MARGIN = 0.1
DIALOGUE_SIZE_RATIO = 0.054
BUBBLE_SIZE_RATIO = 0.06
SFX_MAX_FONT_SIZE = 400.0
SFX_SOFT_JITTER = 0.6
SFX_ACTION_JITTER = 0.3


def is_sfx(region) -> bool:
    """Lettered as a sound effect: SFX regions only (a suggestion letters as its kind)."""
    return region.kind.value == "sfx"


def _legacy_area(region) -> Rect:
    if region.kind.value == "bubble" and region.bubble_box is not None and region.sfx_reading is None:
        bubble = Rect.from_box(region.bubble_box)
        inset = bubble.inset(bubble.w * 0.15, bubble.h * 0.15)
        if region.text_box is not None:
            return inset.union(Rect.from_box(region.text_box)).intersection(bubble)
        return inset
    return Rect.from_box(region.text_box or region.bubble_box or [0, 0, 1, 1])


def text_frame(region) -> tuple[Rect, str]:
    """Where text may go and its outline: the ellipse inside a bubble, else the text box."""
    if region.kind.value == "bubble" and region.bubble_box is not None:
        bubble = Rect.from_box(region.bubble_box)
        return bubble.inset(bubble.w * BUBBLE_MARGIN, bubble.h * BUBBLE_MARGIN), ELLIPSE
    return _legacy_area(region), RECT


def font_ceiling(region) -> float:
    """The largest size a region should use: dialogue never outgrows the original lettering."""
    if region.text_box is None:
        return 72.0
    box = Rect.from_box(region.text_box)
    if is_sfx(region) or region.kind.value == "text":
        return box.h * 0.95
    lines = max(1, len([s for s in (region.source_text or "").split("\n") if s]))
    return max(24.0, box.h / lines * 0.72)


@dataclass
class Typesetter:
    verbatim: bool = False  # a person's text: no punctuation rewriting, every break kept
    punctuated: bool = False  # the work's own punctuation rules were applied: no rewriting either
    min_font_size: float = 12.0
    max_font_size: float = 220.0
    line_spacing: float = 1.22
    preferred_lines_min_ratio: float = 0.7
    block_aspect_bias: float = 0.8
    bubble_shrink_limit: float = 0.85
    run_margin: float = 0.12  # room at both ends of a line in a bubble, as a fraction of the size
    _widths: dict = field(default_factory=dict, repr=False, compare=False)

    # -- measurement ------------------------------------------------------------------------

    def width(self, text: str, size: float, style: Style) -> float:
        key = (text, size, style.font_name)
        hit = self._widths.get(key)
        if hit is None:
            hit = FONTS.measure(style.font_name, size, text)
            if len(self._widths) > 20000:
                self._widths.clear()
            self._widths[key] = hit
        return hit

    def _measure(self, size: float, style: Style):
        return lambda s: self.width(s, size, style)

    # -- public entry points ----------------------------------------------------------------

    def layout(self, text: str, area: Rect, style: Style, shape: str = RECT, ceiling: float | None = None) -> Layout:
        setter = self
        if ceiling is not None:
            setter = replace(self, max_font_size=max(self.min_font_size, min(self.max_font_size, ceiling)))
            setter._widths = self._widths
        return setter._fit(text if self.verbatim or self.punctuated else tx.normalize(text), area, shape, style)

    def layout_fixed(
        self, text: str, area: Rect, style: Style, size: float, shape: str = RECT, line_spacing: float | None = None
    ) -> Layout:
        """A size the user chose: lines re-wrapped to the area at that size, overflowing rather than shrinking."""
        setter = self if line_spacing is None else self.with_spacing(line_spacing)
        normalized = text if self.verbatim or self.punctuated else tx.normalize(text)
        paras = tx.paragraphs(normalized, self.verbatim)
        width = self._measure(size, style)
        if len(paras) > 1:
            lines = tx.hard_wrap(paras, width, max(area.w, size))
        else:
            joined = "".join(paras)
            lines = setter._wrap_shape(joined, size, area, shape, style)
            if lines is None:
                lines = tx.wrap(joined, width, lambda _i: max(area.w, size))
        return Layout(area, size, lines, style, size * setter.line_spacing)

    def with_spacing(self, spacing: float) -> Typesetter:
        other = replace(self, line_spacing=spacing)
        other._widths = self._widths
        return other

    # -- fitting ----------------------------------------------------------------------------

    def line_limit(self, index: int, count: int, size: float, area: Rect, shape: str) -> float:
        if shape != ELLIPSE:
            return area.w
        line_height = size * self.line_spacing
        top = area.mid_y - count * line_height / 2 + index * line_height
        glyph_top = top + (line_height - size) / 2
        glyph_bottom = glyph_top + size
        a, b = area.w / 2, area.h / 2
        dy = max(abs(glyph_top - area.mid_y), abs(glyph_bottom - area.mid_y))
        if dy >= b:
            return 0.0
        return 2 * a * math.sqrt(1 - (dy / b) * (dy / b))

    def _fits(self, lines: list[str], size: float, area: Rect, shape: str, style: Style) -> bool:
        if len(lines) * size * self.line_spacing > area.h:
            return False
        return all(
            self.width(line, size, style) <= self.line_limit(i, len(lines), size, area, shape)
            for i, line in enumerate(lines)
        )

    def _wrap_shape(self, text: str, size: float, area: Rect, shape: str, style: Style) -> list[str] | None:
        scored = self._scored_wrap(text, size, area, shape, style)
        return None if scored is None else scored[0]

    def _scored_wrap(self, text: str, size: float, area: Rect, shape: str, style: Style):
        width = self._measure(size, style)
        if shape == RECT:
            lines = tx.wrap(text, width, lambda _i: area.w)
            return (lines, 0.0) if self._fits(lines, size, area, shape, style) else None
        max_lines = int(area.h / (size * self.line_spacing))
        if max_lines < 1:
            return None
        target = area.w / area.h * self.block_aspect_bias
        best = None
        for count in range(1, max_lines + 1):
            lines = self._balanced(text, count, size, area, style)
            if lines is None:
                continue
            n = len(lines)
            mended = tx.destub(lines, width, lambda i, n=n: self.line_limit(i, n, size, area, ELLIPSE))
            if self._fits(mended, size, area, ELLIPSE, style):
                lines = mended
            block_width = max((width(line) for line in lines), default=0.0)
            block_height = len(lines) * size * self.line_spacing
            score = abs(math.log(max(block_width, 1) / block_height / target))
            if len(lines) > 1:
                short = sum(
                    1 for line in lines if len([c for c in line if c not in tx.NO_LINE_START]) <= 1 or len(line) <= 2
                )
                score += 0.4 * short
                score += 1.0 * sum(1 for i, line in enumerate(lines) if tx.is_stub(line, leading=i == 0))
            if len(lines) > 1 and len(text) / len(lines) < 3.5:
                score += 1.5
            pauses = sum(1 for line in lines[:-1] if line and line[-1] in tx.PAUSE_MARKS)
            if len(lines) > 1:
                score -= 0.25 * pauses / (len(lines) - 1)
            if best is None or score < best[1]:
                best = (lines, score)
        return best

    def _balanced(self, text: str, count: int, size: float, area: Rect, style: Style) -> list[str] | None:
        width = self._measure(size, style)

        def attempt(factor: float) -> list[str]:
            return tx.wrap(
                text, width, lambda i: factor * self.line_limit(min(i, count - 1), count, size, area, ELLIPSE)
            )

        full = attempt(1.0)
        if len(full) > count or not self._fits(full, size, area, ELLIPSE, style):
            return None
        lo, hi = 0.15, 1.0
        best = full
        for _ in range(12):
            mid = (lo + hi) / 2
            lines = attempt(mid)
            if len(lines) <= count and self._fits(lines, size, area, ELLIPSE, style):
                best, hi = lines, mid
            else:
                lo = mid
        return best

    def _largest_size(self, area: Rect, fits) -> float | None:
        size = math.floor(min(self.max_font_size, max(self.min_font_size, area.h)))
        while size >= self.min_font_size:
            if fits(size):
                return float(size)
            size -= 1
        return None

    def _fit(self, text: str, area: Rect, shape: str, style: Style) -> Layout:
        preferred = tx.paragraphs(text, self.verbatim)
        if len(preferred) > 1:

            def hard(size: float) -> list[str]:
                return tx.hard_wrap(preferred, self._measure(size, style), area.w)

            size = self._largest_size(area, lambda s: self._fits(hard(s), s, area, shape, style))
            if size is not None:
                return Layout(area, size, hard(size), style, size * self.line_spacing)
            size = self.min_font_size
            return Layout(area, size, hard(size), style, size * self.line_spacing)

        joined = "".join(preferred)
        keep = self._largest_size(area, lambda s: self._fits(preferred, s, area, shape, style))
        rewrap = self._largest_size(area, lambda s: self._wrap_shape(joined, s, area, shape, style) is not None)
        if shape == ELLIPSE and rewrap is not None:
            top = rewrap
            best_score = math.inf
            size = top
            first = self._scored_wrap(joined, top, area, shape, style)
            lone = any(tx.is_stub(line, leading=i == 0) for i, line in enumerate(first[0] if first else []))
            floor_ratio = 0.6 if lone else self.bubble_shrink_limit
            while size >= max(self.min_font_size, top * floor_ratio):
                scored = self._scored_wrap(joined, size, area, shape, style)
                if scored is not None:
                    total = scored[1] + 4 * (1 - size / top)
                    if total < best_score - 0.01:
                        best_score, rewrap = total, size
                size -= 1
        if shape == RECT and keep is not None and keep >= (rewrap or 0) * self.preferred_lines_min_ratio:
            size, lines = keep, preferred
        else:
            wrapped = self._wrap_shape(joined, rewrap, area, shape, style) if rewrap is not None else None
            if wrapped is not None:
                size, lines = rewrap, wrapped
            else:  # does not fit even at the minimum size: overflow rather than drop text
                size = self.min_font_size
                lines = tx.wrap(joined, self._measure(size, style), lambda _i: area.w)

        def stubs(ls: list[str]) -> int:
            return sum(1 for i, line in enumerate(ls) if tx.is_stub(line, leading=i == 0))

        if shape == RECT and len(lines) >= 2 and stubs(lines) * 2 >= len(lines) and area.h > area.w * 1.3:
            side = math.sqrt(area.w * area.h)
            wider = Rect(area.mid_x - side / 2, area.mid_y - side / 2, side, side)
            retry = self._fit(text, wider, shape, style)
            if stubs(retry.lines) < stubs(lines):
                return retry
        return Layout(area, size, lines, style, size * self.line_spacing)
