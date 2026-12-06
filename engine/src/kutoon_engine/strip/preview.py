"""Debug overview of a virtual strip.

    uv run python -m kutoon_engine.strip.preview /abs/path/to/chapter -o overview.png

Draws the whole chapter downscaled into side-by-side columns, with a red line
and the slice number at every slice boundary, so ordering and width
normalization can be checked by eye. Prints the layout as JSON on stdout.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from kutoon_engine.schemas import StripLayout
from kutoon_engine.strip.layout import StripError, build_layout
from kutoon_engine.strip.reader import StripReader

BOUNDARY = (230, 40, 40)
GUTTER = 12


def render_overview(layout: StripLayout, column_width: int = 200, column_height: int = 2400) -> Image.Image:
    scale = column_width / layout.width
    scaled_height = max(1, math.ceil(layout.height * scale))
    columns = max(1, math.ceil(scaled_height / column_height))
    canvas = Image.new("RGB", (columns * (column_width + GUTTER) - GUTTER, min(scaled_height, column_height)), "white")
    reader = StripReader(layout)

    # Render band by band in strip space so memory stays bounded for any chapter length.
    band_strip_height = max(1, int(column_height / scale))
    for col in range(columns):
        y0 = col * band_strip_height
        if y0 >= layout.height:
            break
        y1 = min(layout.height, y0 + band_strip_height)
        band = reader.crop(y0, y1).resize((column_width, max(1, round((y1 - y0) * scale))), Image.Resampling.BILINEAR)
        canvas.paste(band, (col * (column_width + GUTTER), 0))

    draw = ImageDraw.Draw(canvas)
    for s in layout.slices:
        y = s.offset_y * scale
        col = min(columns - 1, int(y // column_height))
        local_y = y - col * column_height
        x = col * (column_width + GUTTER)
        draw.line([(x, local_y), (x + column_width, local_y)], fill=BOUNDARY, width=2)
        draw.text((x + 4, local_y + 2), f"#{s.index} {s.file}", fill=BOUNDARY)
    return canvas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", help="absolute chapter folder or single image")
    parser.add_argument("-o", "--output", type=Path, help="write the overview PNG here")
    parser.add_argument("--column-width", type=int, default=200)
    args = parser.parse_args(argv)

    try:
        layout = build_layout(Path(args.path).expanduser().resolve())
    except StripError as exc:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1

    print(layout.model_dump_json(by_alias=True, indent=2))
    if args.output:
        render_overview(layout, column_width=args.column_width).save(args.output)
        print(f"overview written to {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
