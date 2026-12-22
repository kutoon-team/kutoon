"""Lettering inside a bubble's real outline (M5 P2, port of EngineKit's BubbleLayout).

The inside is found on the clean image (text erased, so it is one flat colour) by a flood fill from
the text's centre; every line then gets the width the bubble has at its own height and the block is
centred on the bubble's mass, so irregular and cloud-shaped bubbles no longer push the text aside.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image

from kutoon_engine.typeset import text as tx
from kutoon_engine.typeset.layout import Layout, Rect, Style, Typesetter

#: Gradient-filled bubbles: a step between neighbouring cells (RGB sum, on the ≤180 px grid) that
#: counts as the same fill, and how far from the seed colour such a fill may drift.
SMOOTH_STEP = 24
FILL_REACH = 210


@dataclass
class BubbleMask:
    frame: Rect  # strip pixels covered by the grid
    cells: np.ndarray  # rows × columns, True = inside the bubble

    @property
    def rows(self) -> int:
        return self.cells.shape[0]

    @property
    def columns(self) -> int:
        return self.cells.shape[1]

    @property
    def _cell(self) -> tuple[float, float]:
        return self.frame.w / self.columns, self.frame.h / self.rows

    @property
    def vertical_extent(self) -> tuple[float, float]:
        rows = np.flatnonzero(self.cells.any(axis=1))
        if rows.size == 0:
            return self.frame.y, self.frame.max_y
        ch = self._cell[1]
        return self.frame.y + rows[0] * ch, self.frame.y + (rows[-1] + 1) * ch

    @property
    def centroid_x(self) -> float:
        _ys, xs = np.nonzero(self.cells)
        if xs.size == 0:
            return self.frame.mid_x
        return self.frame.x + (xs.mean() + 0.5) * self._cell[0]

    def interval(self, y0: float, y1: float, around: float) -> tuple[float, float] | None:
        """The run inside the bubble across rows [y0, y1] containing x (narrowest over the band)."""
        cw, ch = self._cell
        r0 = math.floor((y0 - self.frame.y) / ch)
        r1 = math.ceil((y1 - self.frame.y) / ch) - 1
        if r0 < 0 or r1 >= self.rows or r0 > r1:
            return None
        cx = int((around - self.frame.x) / cw)
        left, right = 0, self.columns - 1
        for r in range(r0, r1 + 1):
            row = self.cells[r]
            c = min(max(cx, 0), self.columns - 1)
            if not row[c]:
                inside = np.flatnonzero(row)
                if inside.size == 0:
                    return None
                c = int(inside[np.argmin(np.abs(inside - c))])
            lo = c
            while lo > 0 and row[lo - 1]:
                lo -= 1
            hi = c
            while hi < self.columns - 1 and row[hi + 1]:
                hi += 1
            left, right = max(left, lo), min(right, hi)
        if right < left:
            return None
        return self.frame.x + left * cw, self.frame.x + (right + 1) * cw


def detect_mask(
    clean: np.ndarray, scale: float, offset_y: float, bubble: Rect, seed: tuple[float, float]
) -> BubbleMask | None:
    """Flood-fills the bubble inside on the clean slice (RGB, native pixels); None when it leaks."""
    window = bubble.inset(-bubble.w * 0.04, -bubble.h * 0.04)
    height, width = clean.shape[:2]
    nx0 = max(0.0, window.x / scale)
    ny0 = max(0.0, (window.y - offset_y) / scale)
    nx1 = min(float(width), window.max_x / scale)
    ny1 = min(float(height), (window.max_y - offset_y) / scale)
    # CGRect.integral: outward to whole pixels.
    ix0, iy0, ix1, iy1 = math.floor(nx0), math.floor(ny0), math.ceil(nx1), math.ceil(ny1)
    if ix1 - ix0 <= 8 or iy1 - iy0 <= 8:
        return None
    crop = clean[iy0:iy1, ix0:ix1, :3]
    f = min(1.0, 180 / max(ix1 - ix0, iy1 - iy0))
    w, h = max(8, int((ix1 - ix0) * f)), max(8, int((iy1 - iy0) * f))
    px = np.asarray(Image.fromarray(np.ascontiguousarray(crop)).resize((w, h), Image.HAMMING), dtype=np.int32)
    strip_frame = Rect(ix0 * scale, offset_y + iy0 * scale, (ix1 - ix0) * scale, (iy1 - iy0) * scale)
    sx = int((seed[0] - strip_frame.x) / strip_frame.w * w)
    sy = int((seed[1] - strip_frame.y) / strip_frame.h * h)
    if not (0 <= sx < w and 0 <= sy < h):
        return None
    patch = px[max(0, sy - 2) : sy + 3, max(0, sx - 2) : sx + 3].reshape(-1, 3)
    fill = np.median(patch, axis=0)
    distance = np.abs(px - fill).sum(axis=2)
    similar = distance <= 60
    # A box filled with a gradient or soft shading (white fading to grey across a caption box): the
    # fill also spreads where the colour changes smoothly from one cell to the next, so the whole
    # inside is found and the text centred in it; an outline (a sharp step) still stops it.
    near = distance <= FILL_REACH
    cells = np.zeros((h, w), bool)
    stack = [(sx, sy)]
    cells[sy, sx] = True
    count = touches_edge = 0
    while stack:
        x, y = stack.pop()
        count += 1
        if x in (0, w - 1) or y in (0, h - 1):
            touches_edge += 1
        here = px[y, x]
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= nx < w and 0 <= ny < h and not cells[ny, nx]:
                smooth = near[ny, nx] and int(np.abs(px[ny, nx] - here).sum()) <= SMOOTH_STEP
                if similar[ny, nx] or smooth:
                    cells[ny, nx] = True
                    stack.append((nx, ny))
    if count / (w * h) <= 0.3 or touches_edge >= 2 * (w + h) * 0.25:
        return None
    gap = max(2, w // 25)
    for y in range(h):  # close small holes (leftover specks, outline nicks) row by row
        inside = np.flatnonzero(cells[y])
        if inside.size == 0:
            continue
        x, r = int(inside[0]), int(inside[-1])
        while x <= r:
            if not cells[y, x]:
                e = x
                while e <= r and not cells[y, e]:
                    e += 1
                if e - x <= gap:
                    cells[y, x:e] = True
                x = e
            else:
                x += 1
    return BubbleMask(strip_frame, cells)


def layout_in_bubble(
    setter: Typesetter, text: str, mask: BubbleMask, style: Style, cap: float, exact_size: bool = False
) -> Layout | None:
    """For every line count, the largest size whose balanced lines fit the bubble at each line's
    height; then the best of those (large, no 1–2 character tails, a block shaped like the bubble)."""
    source = text if setter.verbatim or setter.punctuated else tx.normalize(text)
    if not setter.verbatim and not setter.punctuated:
        source = source.replace("……", "…")  # one ellipsis, as scanlations do
    paras = tx.paragraphs(source, setter.verbatim)
    joined = "".join(paras)
    if not joined:
        return None
    top, bottom = mask.vertical_extent
    height = bottom - top
    axis = mask.centroid_x
    bubble_width = mask.frame.w
    spacing = setter.line_spacing

    def margin(size: float) -> float:
        return max(2.0, math.ceil(size * 0.12))

    def attempt(size: float, count: int):
        line_height = size * spacing
        block = count * line_height
        if block > height - 2 * margin(size):
            return None
        block_top = top + (height - block) / 2
        limits: list[tuple[float, float]] = []
        for i in range(count):
            y0 = block_top + i * line_height + (line_height - size) / 2
            run = mask.interval(y0, y0 + size, axis)
            if run is None:
                return None
            m = max(margin(size), math.ceil(size * setter.run_margin))
            if run[1] - run[0] - 2 * m <= size:
                return None
            limits.append((run[0] + m, run[1] - m))
        width = setter._measure(size, style)

        def limit(i: int) -> float:
            lo, hi = limits[min(i, count - 1)]
            return hi - lo

        def wrapped(factor: float) -> list[str]:
            return tx.wrap(joined, width, lambda i: limit(i) * factor)

        def fits_limits(lines: list[str]) -> bool:
            return len(lines) <= count and all(width(line) <= limit(i) for i, line in enumerate(lines))

        options: list[list[str]] = []
        if len(paras) > 1:
            lines: list[str] = []
            for paragraph in paras:
                offset = len(lines)

                def plimit(i: int, offset=offset) -> float:
                    return limit(offset + i)

                lines += tx.destub(tx.wrap(paragraph, width, plimit), width, plimit)
            if not fits_limits(lines):
                return None
            options.append(lines)
        even = wrapped(1.0)
        if len(paras) == 1 and fits_limits(even):
            lo, hi = 0.2, 1.0
            for _ in range(10):
                mid = (lo + hi) / 2
                lines = wrapped(mid)
                if fits_limits(lines):
                    even, hi = lines, mid
                else:
                    lo = mid
            options.append(even)
        pieces = tx.phrases(joined)
        if len(paras) == 1 and len(pieces) > 1:
            for split in tx.splits(len(pieces), count):
                lines = ["".join(pieces[a : b + 1]) for a, b in split]
                if fits_limits(lines):
                    options.append(lines)
        for option in list(options):
            mended = tx.destub(option, width, limit)
            if mended != option and fits_limits(mended):
                options.append(mended)
        # Only as many lines as were measured: fewer would be re-centred onto rows whose width was
        # never checked (a line ran out of the bubble, 笑面夜叉 4话 #102); that count is tried itself.
        options = [o for o in options if len(o) == count]
        if not options:
            return None

        def penalties(lines: list[str]) -> float:
            mid = sum(1 for line in lines[:-1] if not (line and line[-1] in tx.PAUSE_MARKS))
            tail = 1 if len(lines) > 1 and len(lines[-1]) <= 2 and len(joined) > 4 else 0
            stubs = sum(1 for i, line in enumerate(lines) if tx.is_stub(line, leading=i == 0)) if len(lines) > 1 else 0
            return 0.09 * mid + 0.12 * tail + 0.25 * stubs

        best = min(options, key=penalties)  # first of the lowest, like Swift's min(by:)
        used = len(best)
        used_top = top + (height - used * line_height) / 2
        centers: list[float] = []
        for i in range(used):
            y0 = used_top + i * line_height + (line_height - size) / 2
            run = mask.interval(y0, y0 + size, axis) or limits[min(i, count - 1)]
            centers.append((run[0] + run[1]) / 2)
        lonely = (
            sum(1 for line in best if len([c for c in line if c not in tx.NO_LINE_START]) <= 1) if len(best) > 1 else 0
        )
        block_width = max((width(line) for line in best), default=0.0)
        aspect = abs(math.log(max(block_width, 1) / (used * line_height) / (bubble_width / height * 0.85)))
        score = size * (1 - penalties(best) - 0.12 * lonely - 0.04 * min(aspect, 2))
        return size, best, centers, used_top, score

    best = None
    first_fit = None
    size = math.floor(cap)
    while size >= setter.min_font_size:
        lone = (
            best is not None
            and len(best[1]) > 1
            and any(tx.is_stub(line, leading=i == 0) for i, line in enumerate(best[1]))
        )
        if first_fit is not None and size < first_fit * (0.6 if lone else 0.75):
            break
        if exact_size and size < math.floor(cap):
            break
        max_lines = max(1, int(height / (size * spacing)))
        for count in range(1, min(max_lines, 12) + 1):
            c = attempt(float(size), count)
            if c is not None and c[4] > (best[4] if best else 0):
                best = c
        if best is not None and first_fit is None:
            first_fit = size
        size -= 1
    if best is None:
        return None
    chosen_size, lines, centers, block_top, _score = best
    line_height = chosen_size * spacing
    area = Rect(mask.frame.x, block_top, mask.frame.w, len(lines) * line_height)
    return Layout(area, chosen_size, lines, style, line_height, line_centers=centers)
