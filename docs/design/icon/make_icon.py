"""The 咕咚汉化 icon: two speech bubbles, 咕 and 咚 (user's choice, 2026-12-22).

    engine/.venv/bin/python docs/design/icon/make_icon.py docs/design/icon
    (then, in desktop/: npx tauri icon ../docs/design/icon/icon-1024.png; remove icons/android and icons/ios)

Writes icon-1024.png (the app icons are made from it) and icon.svg (text as paths, so it shows
without the font: the website's and the desktop page's favicon).
"""
import sys
import skia

OUT = sys.argv[1]
BG, DARK, ORANGE, WHITE = 0xFFFFF4EC, 0xFF1F2430, 0xFFE8590C, 0xFFFFFFFF
FONT = skia.Typeface("PingFang SC", skia.FontStyle.Bold())


def bubble(x0, y0, x1, y1, tail):
    """A rounded box with a triangular tail (three points), as one outline."""
    box = skia.Path()
    box.addRRect(skia.RRect.MakeRectXY(skia.Rect(x0, y0, x1, y1), 6, 6))
    t = skia.Path()
    t.moveTo(*tail[0])
    for pt in tail[1:]:
        t.lineTo(*pt)
    t.close()
    return skia.Op(box, t, skia.PathOp.kUnion_PathOp)


B1 = bubble(4, 7, 40, 31, [(21, 29), (13, 38), (12, 29)])
B2 = bubble(24, 29, 60, 53, [(43, 51), (52, 59), (52, 51)])


def glyph(canvas, ch, cx, cy, size):
    font = skia.Font(FONT, size)
    w = font.measureText(ch)
    bounds = skia.Rect()
    font.measureText(ch, bounds=bounds)
    canvas.drawString(ch, cx - w / 2, cy - (bounds.top() + bounds.bottom()) / 2, font, skia.Paint(AntiAlias=True, Color=WHITE))


def draw(canvas):
    canvas.drawRoundRect(skia.Rect(0, 0, 64, 64), 15, 15, skia.Paint(AntiAlias=True, Color=BG))
    canvas.drawPath(B1, skia.Paint(AntiAlias=True, Color=DARK))
    glyph(canvas, "咕", 20, 18.5, 16)
    # The orange bubble sits on the dark one: a ring of background colour keeps them apart.
    canvas.drawPath(B2, skia.Paint(AntiAlias=True, Color=BG, Style=skia.Paint.kStroke_Style, StrokeWidth=3, StrokeJoin=skia.Paint.kRound_Join))
    canvas.drawPath(B2, skia.Paint(AntiAlias=True, Color=ORANGE))
    glyph(canvas, "咚", 42, 41, 16)


surface = skia.Surface(1024, 1024)
with surface as c:
    c.clear(0x00000000)
    c.scale(16, 16)
    draw(c)
surface.makeImageSnapshot().save(OUT + "/icon-1024.png", skia.kPNG)

stream = skia.DynamicMemoryWStream()
svg = skia.SVGCanvas.Make(skia.Rect(0, 0, 64, 64), stream, skia.SVGCanvas.kConvertTextToPaths_Flag | skia.SVGCanvas.kNoPrettyXML_Flag)
draw(svg)
del svg
svg_text = bytes(stream.detachAsData()).decode()
svg_text = svg_text.replace('width="64" height="64">', 'width="64" height="64" viewBox="0 0 64 64">', 1)
open(OUT + "/icon.svg", "w", encoding="utf-8").write(svg_text)
print("ok")
