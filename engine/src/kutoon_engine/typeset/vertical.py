"""竖排: Chinese set in columns read top to bottom, right to left (manga's tall bubbles).

Fitting reuses the horizontal typesetter on the area turned a quarter: its lines are the columns,
measured by how far they run down the page, so the size search, line-break rules and bubble shapes
all apply unchanged. Drawing stacks each column's characters with the punctuation of vertical
writing: 。，、 in the top-right corner of their cell; brackets, ellipses, dashes and tildes turned a
quarter; two marks (!! ?!) side by side in one cell.

Turning maps a strip point (x, y) to (y, -x): the turned layout's first line is the rightmost column.
"""

from __future__ import annotations

import re
from dataclasses import fields, replace

from kutoon_engine.typeset.bubble import BubbleMask
from kutoon_engine.typeset.layout import Layout, Rect, Style, Typesetter

TURNED = frozenset("…‥—―～~（）()「」『』“”‘’《》〈〉【】[]{}-–ー")
CORNER = frozenset("。，、．,.")
_CELLS = re.compile(r"[!?！？]{2}|.", re.DOTALL)
NARROW_ADVANCE = 0.7  # Latin letters and digits stand upright, closer together
SPACE_ADVANCE = 0.5
COLUMN_END_MARGIN = 0.45  # a column keeps clear of the bubble's top and bottom (they often meet a panel border)


def cells(text: str) -> list[str]:
    """The cells a column holds: one character each, or two marks set side by side."""
    return _CELLS.findall(text)


def advance(cell: str, size: float) -> float:
    if cell.isspace():
        return size * SPACE_ADVANCE
    if len(cell) == 1 and cell.isascii() and cell.isalnum():
        return size * NARROW_ADVANCE
    return size


def column_length(text: str, size: float) -> float:
    return sum(advance(c, size) for c in cells(text))


class VerticalSetter(Typesetter):
    """The typesetter measuring a line as a column: its length down the page."""

    def width(self, text: str, size: float, style: Style) -> float:
        return column_length(text, size)


def vertical_setter(setter: Typesetter) -> VerticalSetter:
    out = VerticalSetter(**{f.name: getattr(setter, f.name) for f in fields(setter) if f.init and f.name != "_widths"})
    out.run_margin = COLUMN_END_MARGIN
    return out


def turned(rect: Rect) -> Rect:
    """A strip rectangle in the turned frame."""
    return Rect(rect.y, -rect.max_x, rect.h, rect.w)


def unturned(rect: Rect) -> Rect:
    """A turned-frame rectangle back on the strip."""
    return Rect(-rect.max_y, rect.x, rect.h, rect.w)


def turned_mask(mask: BubbleMask) -> BubbleMask:
    f = mask.frame
    return BubbleMask(Rect(f.y, -f.max_x, f.h, f.w), mask.cells.T[::-1, :].copy())


def upright(layout: Layout) -> Layout:
    """A layout fitted in the turned frame, as columns on the strip (per-column centres stay: the
    turned frame's x is the strip's y)."""
    return replace(layout, area=unturned(layout.area), vertical=True, stagger=0.0)


def column_x(layout: Layout, index: int) -> float:
    """Strip x of a column's centre (the first column is the rightmost)."""
    total = len(layout.lines) * layout.line_height
    return layout.area.mid_x + total / 2 - (index + 0.5) * layout.line_height


def column_top(layout: Layout, index: int) -> float:
    """Strip y where a column starts: centred on its own middle in an irregular bubble, else all
    columns hang from one line with the block centred (flush top or bottom by the style's align)."""
    size = layout.font_size
    length = column_length(layout.lines[index], size)
    if layout.align == "left":
        return layout.area.y
    if layout.align == "right":
        return layout.area.max_y - length
    centers = layout.line_centers
    if centers and index < len(centers):
        return centers[index] - length / 2
    longest = max((column_length(c, size) for c in layout.lines), default=0.0)
    return layout.area.mid_y - longest / 2


def block(layout: Layout) -> tuple[float, float, float, float]:
    """(centre x, centre y, width, height) of the columns as drawn."""
    tops = [column_top(layout, i) for i in range(len(layout.lines))]
    bottoms = [t + column_length(c, layout.font_size) for t, c in zip(tops, layout.lines, strict=True)]
    y0, y1 = min(tops, default=layout.area.mid_y), max(bottoms, default=layout.area.mid_y)
    return layout.area.mid_x, (y0 + y1) / 2, len(layout.lines) * layout.line_height, y1 - y0
