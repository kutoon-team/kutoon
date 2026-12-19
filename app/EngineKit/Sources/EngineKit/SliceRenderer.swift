import CoreGraphics
import CoreText
import Foundation
import ImageIO

/// Renders one output slice: the clean image plus every translation that overlaps it.
///
/// Regions that cross a seam are drawn in both slices with the slice's offset; each context
/// clips to its own bounds, so the halves meet exactly at the seam.
public struct SliceRenderer: Sendable {
    public var typesetter = Typesetter()
    /// The work's lettering defaults, under each region's own adjustments.
    public var defaults = TypesetDefaults()
    /// Automatic layouts already worked out by this renderer (see `lettering`).
    let memo = LayoutMemo()

    /// Images of another slice (clean, original), so an SFX that crosses a seam is measured on
    /// both halves and lettered the same way in each slice.
    public typealias SliceImages = (StripSlice) -> (clean: CGImage, original: CGImage?)?

    public init(fonts: Typesetter.Fonts = .standard, defaults: TypesetDefaults = TypesetDefaults()) {
        typesetter.fonts = fonts
        self.defaults = defaults
    }

    /// The lettering actually drawn for one region (what the inspector shows as "automatic").
    public struct Lettering: Sendable, Equatable {
        public var fontName: String
        public var fontSize: CGFloat
        public var fill: String
        public var opacity: CGFloat = 1
        public var stroke: String?
        public var strokeRatio: CGFloat
        public var jitter: CGFloat = 0
        public var rotationDegrees: CGFloat
        public var lineSpacing: CGFloat
        public var area: CGRect
        /// The characters drawn (lines joined), to check what reaches the page.
        public var text: String
        /// The drawn lines and the size of the text block before rotation (strip pixels), centred
        /// on `area`'s centre: the frame the 译图 text handles go around.
        public var lines: [String] = []
        public var blockSize: CGSize = .zero

        public var center: CGPoint { CGPoint(x: area.midX, y: area.midY) }
    }

    /// - Parameters:
    ///   - clean: the slice with the source text erased (native slice pixels).
    ///   - original: the untouched slice, used to pick the SFX colour.
    ///   - rows: native pixel rows to render (a band of the slice for fast previews); nil = all.
    ///   - lettering: receives what was drawn per region id.
    public func render(
        slice: StripSlice, layout: StripLayout, regions: [ReviewRegion], clean: CGImage, original: CGImage?,
        rows: Range<Int>? = nil, lettering: ((String, Lettering) -> Void)? = nil, neighbors: SliceImages? = nil
    ) -> CGImage? {
        let width = clean.width
        let band = rows.map { max(0, $0.lowerBound)..<min(clean.height, $0.upperBound) } ?? 0..<clean.height
        guard !band.isEmpty, let ctx = CGContext(
            data: nil, width: width, height: band.count, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        // The whole slice drawn shifted so that row `band.lowerBound` lands at the top of the context.
        ctx.draw(clean, in: CGRect(x: 0, y: CGFloat(band.upperBound - clean.height), width: CGFloat(width),
                                   height: CGFloat(clean.height)))

        // From here on: strip pixels, y down, origin at the band's top in the strip.
        ctx.translateBy(x: 0, y: CGFloat(band.count))
        ctx.scaleBy(x: 1 / slice.scale, y: -1 / slice.scale)
        ctx.translateBy(x: 0, y: -(CGFloat(slice.offsetY) + CGFloat(band.lowerBound) * slice.scale))
        ctx.setShouldSmoothFonts(false)
        ctx.setAllowsAntialiasing(true)

        let top = CGFloat(slice.offsetY), bottom = top + CGFloat(slice.stripHeight)
        let bandTop = top + CGFloat(band.lowerBound) * slice.scale, bandBottom = top + CGFloat(band.upperBound) * slice.scale
        for region in regions {
            guard let text = region.displayText?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty
            else { continue }
            let (area, _) = Typesetter.textFrame(for: region)
            guard area.maxY > top, area.minY < bottom else { continue }
            guard let drawn = self.lettering(
                for: region, text: text, slice: slice, layout: layout, clean: clean, original: original,
                neighbors: neighbors
            ) else { continue }
            // Skip what cannot reach this band (generous margin: rotation, outlines, offsets).
            let reach = drawn.area.insetBy(dx: -drawn.fontSize * 2, dy: -drawn.fontSize * 2)
                .union(drawn.area.offsetBy(dx: 0, dy: CGFloat(drawn.lines.count) * drawn.lineHeight))
            guard reach.maxY > bandTop, reach.minY < bandBottom else { continue }
            typesetter.draw(drawn, in: ctx)
            lettering?(region.id, Lettering(
                fontName: drawn.style.fontName, fontSize: drawn.fontSize,
                fill: TypesetStyle.hex(drawn.style.fill), opacity: drawn.style.fill.alpha,
                stroke: drawn.style.stroke.map(TypesetStyle.hex),
                strokeRatio: drawn.style.strokeRatio, jitter: drawn.style.jitter, rotationDegrees: drawn.rotation * 180 / .pi,
                lineSpacing: drawn.lineHeight / max(drawn.fontSize, 1), area: drawn.area,
                text: drawn.lines.joined(separator: "\n"), lines: drawn.lines, blockSize: typesetter.blockSize(drawn)
            ))
        }
        return ctx.makeImage()
    }

    /// Largest dialogue size in a bubble: the chapter-wide size, but never above the original
    /// lettering measured on the region's text box (a uniform 6% of the width lettered 72–76 px
    /// where the Korean was 62–67 px, 作品W3 2화, 2026-11-09). A size ratio set in 全局排版 is the
    /// user's own choice and is used as it is.
    func dialogueCap(_ region: ReviewRegion, layout: StripLayout) -> CGFloat {
        let width = CGFloat(layout.width)
        if let ratio = defaults.dialogue.sizeRatio { return width * CGFloat(ratio) }
        return min(width * Typesetter.bubbleSizeRatio, Typesetter.fontCeiling(for: region))
    }

    /// Automatic lettering for a region, then the user's manual adjustments on top.
    func lettering(
        for region: ReviewRegion, text: String, slice: StripSlice, layout: StripLayout, clean: CGImage, original: CGImage?,
        neighbors: SliceImages? = nil
    ) -> Typesetter.Layout? {
        let manual = defaults.effective(region)
        var setter = typesetter
        setter.verbatim = region.translationEdited  // a person's text goes on the page as typed
        let (area, shape) = Typesetter.textFrame(for: region)
        let top = CGFloat(slice.offsetY), bottom = top + CGFloat(slice.stripHeight)
        // The automatic part (bubble shape, SFX measured on the original, size search) is the slow
        // one (100–300 ms) and does not depend on where the text was moved, its angle or colour:
        // remembered, so dragging, turning or recolouring re-renders at once.
        var auto = region
        auto.typeset = TypesetStyle(
            font: manual.font, size: manual.size, direction: manual.direction, lineSpacing: manual.lineSpacing)
        let key = LayoutMemo.Key(
            region: auto, text: text, file: slice.file, offsetY: slice.offsetY, width: layout.width,
            clean: ObjectIdentifier(clean), original: original.map(ObjectIdentifier.init),
            fonts: typesetter.fonts, defaults: defaults)
        var result: Typesetter.Layout
        if let hit = memo.get(key) {
            result = hit
            if let spacing = manual.lineSpacing { setter.lineSpacing = CGFloat(spacing) }
        } else {

            // SFX: letter it like the original (angle, extent, colour), measured on every slice it spans.
            let direction = manual.direction ?? region.sfxDirection
            if Typesetter.isSfx(region), let original, let box = region.textBox?.rect,
               let ink = memo.ink(
                   LayoutMemo.InkKey(
                       id: region.id, box: Box(box), file: slice.file, direction: direction,
                       stacked: Self.isStacked(region, text), clean: ObjectIdentifier(clean), original: ObjectIdentifier(original)),
                   {
                       Self.sfxInk(
                           box: box, region: region, text: text, slice: slice, layout: layout, clean: clean, original: original,
                           neighbors: neighbors, direction: direction
                       )
                   }
               ) {
                var ink = ink
                if direction == "vertical" {  // the column is the detected box (tight around the letters)
                    ink.center = CGPoint(x: box.midX, y: box.midY)
                    ink.length = box.height
                    ink.thickness = box.width
                }
                var style = Typesetter.sfxStyle(ink: ink, fonts: typesetter.fonts)
                if let art = ArtStyle.named(region.sfxStyle) {  // the look Gemini matched to the original
                    style.fontName = art.font
                    style.jitter = CGFloat(art.jitter)
                }
                if let font = manual.font { style.fontName = font }
                let vertical = direction == "vertical"
                let lines = vertical
                    ? text.filter { !$0.isWhitespace }.map(String.init).joined(separator: "\n")  // upright, one per line
                    : Self.isStacked(region, text) && !region.translationEdited
                        ? text.replacingOccurrences(of: " ", with: "\n") : text
                let syllables = (region.sfxReading ?? region.sourceText ?? "").unicodeScalars
                    .filter { (0xAC00...0xD7A3).contains($0.value) }.count
                let perLine = vertical ? syllables : syllables / max(1, lines.split(separator: "\n").count)
                result = setter.sfxLayout(
                    text: lines, ink: ink, style: style, sourceLength: perLine > 0 ? perLine : nil, vertical: vertical)
                if let size = manual.size {
                    let rotation = result.rotation, stagger = result.stagger
                    result = setter.layout(text: lines, in: result.area, style: style, fixedSize: CGFloat(size),
                                           lineSpacing: manual.lineSpacing.map { CGFloat($0) })
                    result.rotation = rotation
                    result.stagger = result.lines.count > 1 ? stagger : 0
                }
            } else {
                let luminance = Self.luminance(of: clean, stripRect: area, slice: slice)
                let sfxColor = original.flatMap { Self.inkColor(of: $0, stripRect: area, slice: slice) }
                var style = Typesetter.style(for: region, background: luminance, sfxColor: sfxColor, fonts: typesetter.fonts)
                if let font = manual.font { style.fontName = font }
                if let spacing = manual.lineSpacing { setter.lineSpacing = CGFloat(spacing) }
                if region.kind == .bubble, !Typesetter.isSfx(region), let bubble = region.bubbleBox?.rect,
                   bubble.minY >= top, bubble.maxY <= bottom,
                   let mask = memo.mask(
                       LayoutMemo.MaskKey(
                           file: slice.file, bubble: Box(bubble), seed: region.textBox ?? Box(bubble), clean: ObjectIdentifier(clean)),
                       {
                           BubbleMask.detect(
                               clean: clean, slice: slice, bubble: bubble,
                               seed: region.textBox.map { CGPoint(x: $0.rect.midX, y: $0.rect.midY) } ?? CGPoint(x: bubble.midX, y: bubble.midY)
                           )
                       }
                   ),
                   let fitted = setter.layoutInBubble(
                       text: text, mask: mask, style: style,
                       cap: manual.size.map { CGFloat($0) } ?? dialogueCap(region, layout: layout),
                       exactSize: manual.size != nil
                   ) {
                    // The bubble's real shape (found on the clean image).
                    result = fitted
                } else if let size = manual.size {
                    result = setter.layout(text: text, in: area, shape: shape, style: style, fixedSize: CGFloat(size))
                } else {
                    let ceiling = shape == .ellipse
                        ? min(CGFloat(layout.width) * Typesetter.dialogueSizeRatio, Typesetter.fontCeiling(for: region))
                        : Typesetter.fontCeiling(for: region)
                    result = setter.layout(text: text, in: area, shape: shape, style: style, ceiling: ceiling)
                }
            }
            memo.set(key, result)
        }

        let alpha = manual.opacity.map { CGFloat($0) } ?? result.style.fill.alpha  // a new colour keeps the see-through
        if let fill = TypesetStyle.color(manual.color) { result.style.fill = fill }
        result.style.fill = result.style.fill.copy(alpha: alpha) ?? result.style.fill
        if let stroke = manual.strokeColor {
            result.style.stroke = stroke == "none" ? nil : TypesetStyle.color(stroke)
            if result.style.stroke != nil, result.style.strokeRatio == 0 { result.style.strokeRatio = 0.08 }
        }
        if let width = manual.strokeWidth {
            result.style.strokeRatio = CGFloat(width)
            if width > 0, result.style.stroke == nil, manual.strokeColor == nil {
                result.style.stroke = CGColor(gray: 1, alpha: 1)
            }
        }
        // A wrap width set by hand (the edge handles): re-wrapped to it at the current size.
        if let width = manual.width, manual.fixedLines(for: text) == nil {
            let size = manual.size.map { CGFloat($0) } ?? result.fontSize
            let spacing = manual.lineSpacing.map { CGFloat($0) } ?? result.lineHeight / max(result.fontSize, 1)
            let frame = CGRect(x: result.area.midX - CGFloat(width) / 2, y: result.area.minY, width: CGFloat(width), height: 1e6)
            let wrapped = setter.layout(text: text, in: frame, style: result.style, fixedSize: size, lineSpacing: spacing)
            result.lines = wrapped.lines
            result.fontSize = size
            result.lineHeight = size * spacing
            result.lineCenters = nil
            result.stagger = result.lines.count > 1 ? result.stagger : 0
        }
        // Lines fixed by hand: exactly these lines at the hand-set size, centred where the
        // automatic layout put the block (no re-wrapping when the box or size changes).
        if let lines = manual.fixedLines(for: text), let size = manual.size {
            result.lines = lines
            result.fontSize = CGFloat(size)
            result.lineHeight = CGFloat(size) * CGFloat(manual.lineSpacing ?? Double(setter.lineSpacing))
            if let centres = result.lineCenters, !centres.isEmpty {
                let mid = centres.reduce(0, +) / CGFloat(centres.count)
                result.area = result.area.offsetBy(dx: mid - result.area.midX, dy: 0)
            }
            result.lineCenters = nil
            result.stagger = lines.count > 1 ? result.stagger : 0
        }
        if let jitter = manual.jitter { result.style.jitter = CGFloat(jitter) }
        if let degrees = manual.rotation { result.rotation = CGFloat(degrees) * .pi / 180 }
        if manual.offsetX != nil || manual.offsetY != nil {
            result.area = result.area.offsetBy(dx: CGFloat(manual.offsetX ?? 0), dy: CGFloat(manual.offsetY ?? 0))
        }
        return result
    }

    // MARK: Sampling

    private static func nativeRect(_ stripRect: CGRect, slice: StripSlice, image: CGImage) -> CGRect? {
        let r = CGRect(
            x: stripRect.minX / slice.scale, y: (stripRect.minY - CGFloat(slice.offsetY)) / slice.scale,
            width: stripRect.width / slice.scale, height: stripRect.height / slice.scale
        ).intersection(CGRect(x: 0, y: 0, width: image.width, height: image.height))
        return r.isNull || r.width < 1 || r.height < 1 ? nil : r.integral
    }

    /// RGBA pixels of a crop, downsampled to at most 48×48.
    private static func pixels(of image: CGImage, rect: CGRect) -> [UInt8]? {
        guard let crop = image.cropping(to: rect) else { return nil }
        let w = min(48, crop.width), h = min(48, crop.height)
        var data = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(
            data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        ctx.interpolationQuality = .medium
        ctx.draw(crop, in: CGRect(x: 0, y: 0, width: w, height: h))
        return data
    }

    /// The SFX ink inside `box`. Inside one slice: measured there. Across a seam: the parts of
    /// every slice it spans are stitched (strip pixels) and measured together, so both slices
    /// letter it identically; without the neighbour's images it falls back to plain lettering.
    static func sfxInk(
        box: CGRect, region: ReviewRegion, text: String, slice: StripSlice, layout: StripLayout,
        clean: CGImage, original: CGImage, neighbors: SliceImages?, direction: String? = nil
    ) -> InkShape? {
        let level = isStacked(region, text) || direction == "horizontal"
        let steep = direction == "rotated"
        let top = CGFloat(slice.offsetY), bottom = top + CGFloat(slice.stripHeight)
        if box.minY >= top, box.maxY <= bottom {
            return inkShape(original: original, clean: clean, stripRect: box, slice: slice, level: level, steep: steep)
        }
        guard let neighbors else { return nil }
        let rect = box.integral
        let w = Int(rect.width), h = Int(rect.height)
        guard w > 0, h > 0,
              let o = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue),
              let c = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { return nil }
        for part in layout.slices {
            let partTop = CGFloat(part.offsetY), partBottom = partTop + CGFloat(part.stripHeight)
            guard partBottom > rect.minY, partTop < rect.maxY else { continue }
            let images: (clean: CGImage, original: CGImage?)
            if part.file == slice.file { images = (clean, original) } else {
                guard let other = neighbors(part) else { return nil }
                images = other
            }
            guard let partOriginal = images.original else { return nil }
            // Draw the whole slice in strip pixels, positioned relative to `rect` (y up in CG).
            let frame = CGRect(
                x: -rect.minX, y: CGFloat(h) - (partBottom - rect.minY),
                width: CGFloat(part.width) * part.scale, height: CGFloat(part.stripHeight)
            )
            o.draw(partOriginal, in: frame)
            c.draw(images.clean, in: frame)
        }
        guard let stitchedOriginal = o.makeImage(), let stitchedClean = c.makeImage() else { return nil }
        let pseudo = StripSlice(
            index: -1, file: "", width: w, height: h, scale: 1, offsetY: Int(rect.minY), stripHeight: h
        )
        // The stitched images start at the box's left edge: measure them from x = 0 and move the
        // result back. (Measuring at the box's own x cropped the wrong columns, found nothing and
        // lettered every SFX across a seam as plain text, 2026-12-19.)
        var shape = inkShape(
            original: stitchedOriginal, clean: stitchedClean, stripRect: rect.offsetBy(dx: -rect.minX, dy: 0),
            slice: pseudo, level: level, steep: steep)
        shape?.center.x += rect.minX
        return shape
    }

    /// A repeated SFX drawn as stacked words (문질 / 문질): set it as staggered lines, not one tilted line.
    static func isStacked(_ region: ReviewRegion, _ text: String) -> Bool {
        let sourceLines = (region.sourceText ?? "").split(separator: "\n").count
        return text.contains(" ") && (sourceLines >= 2 || (region.sfxReading ?? "").contains(" "))
    }

    /// Measures the erased lettering: pixels where the original differs from the clean image.
    /// Principal axes give the angle and extent; the dark (or, on dark art, light) part gives the fill.
    static func inkShape(
        original: CGImage, clean: CGImage, stripRect: CGRect, slice: StripSlice, level: Bool = false, steep: Bool = false
    ) -> InkShape? {
        guard let rect = nativeRect(stripRect, slice: slice, image: original),
              let a = original.cropping(to: rect), let b = clean.cropping(to: rect) else { return nil }
        let side: CGFloat = 200
        let f = min(1, side / max(rect.width, rect.height))
        let w = max(4, Int(rect.width * f)), h = max(4, Int(rect.height * f))
        guard let pa = rgba(a, w, h), let pb = rgba(b, w, h) else { return nil }

        struct Ink { var x: CGFloat; var y: CGFloat; var r: Double; var g: Double; var b: Double
            var lum: Double { 0.2126 * r + 0.7152 * g + 0.0722 * b }
            var sat: Double { let mx = max(r, g, b); return mx < 0.25 ? 0 : (mx - min(r, g, b)) / mx }
        }
        var ink: [Ink] = []
        for y in 0..<h {
            for x in 0..<w {
                let i = (y * w + x) * 4
                let d = abs(Int(pa[i]) - Int(pb[i])) + abs(Int(pa[i + 1]) - Int(pb[i + 1])) + abs(Int(pa[i + 2]) - Int(pb[i + 2]))
                guard d > 90 else { continue }
                ink.append(Ink(x: CGFloat(x), y: CGFloat(y), r: Double(pa[i]) / 255, g: Double(pa[i + 1]) / 255, b: Double(pa[i + 2]) / 255))
            }
        }
        guard ink.count >= 40 else { return nil }

        // The letter body: saturated strokes when there are enough of them (red SFX), else the dark
        // strokes, or the light ones for light lettering on dark art. Outlines and re-synthesised
        // background texture are left out, so they skew neither the colour nor the angle.
        let saturatedInk = ink.filter { $0.sat > 0.35 }
        let darkInk = ink.filter { $0.lum < 0.72 }, lightInk = ink.filter { $0.lum > 0.86 }
        let saturated = Double(saturatedInk.count) >= Double(ink.count) * 0.15
        let lightText = !saturated && Double(darkInk.count) < Double(ink.count) * 0.15
        let body = saturated ? saturatedInk : lightText ? lightInk : darkInk
        guard body.count >= 20 else { return nil }
        func median(_ v: [Double]) -> Double { v.sorted()[v.count / 2] }
        let r = median(body.map(\.r)), g = median(body.map(\.g)), bl = median(body.map(\.b))
        let xs = body.map(\.x), ys = body.map(\.y)

        // Principal axes of the letter body.
        let n = CGFloat(xs.count)
        let mx = xs.reduce(0, +) / n, my = ys.reduce(0, +) / n
        var cxx: CGFloat = 0, cyy: CGFloat = 0, cxy: CGFloat = 0
        for k in xs.indices {
            let dx = xs[k] - mx, dy = ys[k] - my
            cxx += dx * dx; cyy += dy * dy; cxy += dx * dy
        }
        var angle = 0.5 * atan2(2 * cxy, cxx - cyy)
        let tr = cxx + cyy, det = cxx * cyy - cxy * cxy
        let root = max(0, tr * tr / 4 - det).squareRoot()
        let l1 = tr / 2 + root, l2 = max(1e-6, tr / 2 - root)
        // Weakly elongated ink (stacked words): keep it level. Steep text is followed only when
        // the line is known to be turned (the 81° 쾅탕탕탕 people turned by hand; upright syllables
        // stacked downwards look just as steep), and then read top to bottom.
        if level || l1 / l2 < 2.2 || (abs(angle) > .pi * 70 / 180 && !steep) { angle = 0 }
        if steep, angle < -.pi * 60 / 180 { angle += .pi }
        // Extent: every non-outline stroke pixel (dark shading of red letters counts too).
        let (c, s) = (cos(angle), sin(angle))
        // (Not on dark art, where dark pixels are mostly background.)
        var backgroundLum: Double = 0
        for i in stride(from: 0, to: pb.count, by: 4) {
            backgroundLum += 0.2126 * Double(pb[i]) + 0.7152 * Double(pb[i + 1]) + 0.0722 * Double(pb[i + 2])
        }
        backgroundLum /= Double(pb.count / 4) * 255
        let extent = saturated && backgroundLum > 0.45 ? ink.filter { $0.sat > 0.35 || $0.lum < 0.72 } : body
        let ex = extent.map(\.x), ey = extent.map(\.y)
        let along = ex.indices.map { (ex[$0] - mx) * c + (ey[$0] - my) * s }.sorted()
        let across = ex.indices.map { -(ex[$0] - mx) * s + (ey[$0] - my) * c }.sorted()
        func q(_ v: [CGFloat], _ p: CGFloat) -> CGFloat { v[Int(CGFloat(v.count - 1) * p)] }
        func spread(_ v: [CGFloat]) -> CGFloat { q(v, 0.99) - q(v, 0.01) }
        let ca = (q(along, 0.99) + q(along, 0.01)) / 2, cc = (q(across, 0.99) + q(across, 0.01)) / 2
        let cx = mx + ca * c - cc * s, cy = my + ca * s + cc * c

        // Back to strip coordinates (sample → native → strip).
        let toStrip = slice.scale / f
        var shape = InkShape(
            center: CGPoint(
                x: (rect.minX + cx / f) * slice.scale,
                y: CGFloat(slice.offsetY) + (rect.minY + cy / f) * slice.scale
            ),
            angle: angle,
            length: max(spread(along), 4) * toStrip,
            thickness: max(spread(across), 4) * toStrip,
            fill: CGColor(srgbRed: r, green: g, blue: bl, alpha: 1),
            saturated: saturated,
            outlined: !lightText && Double(lightInk.count) > Double(ink.count) * 0.08,
            lightText: lightText
        )
        if !saturated, let see = translucency(original: a, clean: b) {
            shape.fill = see.face
            shape.fillAlpha = see.alpha
            shape.outline = see.outline
            shape.outlineRatio = see.outlineRatio
        }
        return shape
    }

    struct Translucency { var face: CGColor; var alpha: CGFloat; var outline: CGColor?; var outlineRatio: CGFloat }

    /// Translucent lettering: a face laid semi-transparently over the artwork, observed = k·clean + b
    /// (k = 1 − alpha, b = alpha·face colour), so the original follows the picture under it; an
    /// opaque dark outline around it does not. Fitted on the erased pixels; nil for solid ink.
    static func translucency(original: CGImage, clean: CGImage) -> Translucency? {
        // Finer than the shape sampling: the outline is a few pixels wide.
        let f = min(1, 400 / CGFloat(max(original.width, original.height)))
        let w = max(4, Int(CGFloat(original.width) * f)), h = max(4, Int(CGFloat(original.height) * f))
        guard let pa = rgba(original, w, h), let pb = rgba(clean, w, h) else { return nil }
        func rgb(_ p: [UInt8], _ i: Int) -> [Double] { [Double(p[i]), Double(p[i + 1]), Double(p[i + 2])].map { $0 / 255 } }
        func lum(_ v: [Double]) -> Double { 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2] }
        // Outline: erased pixels clearly darker than the picture under them.
        var isOutline = [Bool](repeating: false, count: w * h)
        for p in 0..<(w * h) {
            let o = rgb(pa, p * 4), c = rgb(pb, p * 4)
            isOutline[p] = lum(o) < 0.42 && lum(o) < lum(c) - 0.08
        }
        // Face: grey pixels just inside an outline that the letters visibly changed (not the
        // outline's soft edge, nor a redrawn hair strand far from any letter).
        func grow(_ m: [Bool], _ r: Int) -> [Bool] {
            var out = [Bool](repeating: false, count: w * h)
            for y in 0..<h { for x in 0..<w where m[y * w + x] {
                for yy in max(0, y - r)...min(h - 1, y + r) { for xx in max(0, x - r)...min(w - 1, x + r) {
                    out[yy * w + xx] = true
                } }
            } }
            return out
        }
        let near = grow(isOutline, 7), edge = grow(isOutline, 1)
        var faceO: [[Double]] = [], faceC: [[Double]] = [], outline: [[Double]] = []
        for p in 0..<(w * h) {
            let o = rgb(pa, p * 4), c = rgb(pb, p * 4)
            if isOutline[p] { outline.append(o); continue }
            guard near[p], !edge[p], abs(lum(o) - lum(c)) > 0.08, (o.max() ?? 0) - (o.min() ?? 0) < 0.12 else { continue }
            faceO.append(o); faceC.append(c)
        }
        guard faceO.count >= 150 else { return nil }
        // observed = k·under + b. The redraw is not pixel-aligned with what the letters hide, so
        // fit the medians per band of the picture's brightness, weighted by how many fall in it.
        var bands: [(x: Double, y: Double, n: Double)] = []
        for band in 0..<10 {
            let lo = Double(band) / 10, hi = lo + 0.1
            let ys = faceO.indices.filter { let c = lum(faceC[$0]); return c >= lo && c < hi }.map { lum(faceO[$0]) }
            guard ys.count >= 20 else { continue }
            bands.append((lo + 0.05, ys.sorted()[ys.count / 2], Double(ys.count)))
        }
        guard bands.count >= 3, (bands.last!.x - bands.first!.x) > 0.25 else { return nil }  // too flat to tell
        let n = bands.map(\.n).reduce(0, +)
        let mx = bands.map { $0.x * $0.n }.reduce(0, +) / n, my = bands.map { $0.y * $0.n }.reduce(0, +) / n
        let sxx = bands.map { ($0.x - mx) * ($0.x - mx) * $0.n }.reduce(0, +)
        let sxy = bands.map { ($0.x - mx) * ($0.y - my) * $0.n }.reduce(0, +)
        let k = sxy / sxx
        guard k > 0.12, k < 0.85 else { return nil }
        let alpha = 1 - k
        func median(_ v: [Double]) -> Double { v.sorted()[v.count / 2] }
        let b = (0..<3).map { ch in median(faceO.map { $0[ch] }) - k * median(faceC.map { $0[ch] }) }
        let face = b.map { min(1, max(0, $0 / alpha)) }
        let share = Double(outline.count) / Double(outline.count + faceO.count)
        var dark: CGColor?
        var ratio: CGFloat = 0
        if share > 0.08 {
            let r = median(outline.map { $0[0] }), g = median(outline.map { $0[1] }), bl = median(outline.map { $0[2] })
            dark = CGColor(srgbRed: r, green: g, blue: bl, alpha: 1)
            // Outline width t on both sides of a face stroke s: share ≈ 2t / (s + 2t). A heavy
            // face's stroke is about a tenth of the size.
            ratio = CGFloat(min(0.12, max(0.03, 0.1 * share / max(0.05, 2 * (1 - share)))))
        }
        return Translucency(
            face: CGColor(srgbRed: face[0], green: face[1], blue: face[2], alpha: 1), alpha: CGFloat(alpha),
            outline: dark, outlineRatio: ratio)
    }

    private static func rgba(_ image: CGImage, _ w: Int, _ h: Int) -> [UInt8]? {
        var data = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(
            data: &data, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        ctx.interpolationQuality = .medium
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
        return data
    }

    /// Mean luminance (0…1) of the cleaned background under the text area.
    static func luminance(of image: CGImage, stripRect: CGRect, slice: StripSlice) -> CGFloat {
        guard let rect = nativeRect(stripRect, slice: slice, image: image), let px = pixels(of: image, rect: rect)
        else { return 1 }
        var sum: Double = 0
        for i in stride(from: 0, to: px.count, by: 4) {
            sum += 0.2126 * Double(px[i]) + 0.7152 * Double(px[i + 1]) + 0.0722 * Double(px[i + 2])
        }
        return CGFloat(sum / Double(px.count / 4) / 255)
    }

    /// The dominant saturated colour of the original lettering (red, blue SFX…), or nil for black/white text.
    static func inkColor(of image: CGImage, stripRect: CGRect, slice: StripSlice) -> CGColor? {
        guard let rect = nativeRect(stripRect, slice: slice, image: image), let px = pixels(of: image, rect: rect)
        else { return nil }
        var r: Double = 0, g: Double = 0, b: Double = 0, n: Double = 0
        for i in stride(from: 0, to: px.count, by: 4) {
            let pr = Double(px[i]), pg = Double(px[i + 1]), pb = Double(px[i + 2])
            let mx = max(pr, pg, pb), mn = min(pr, pg, pb)
            guard mx > 40, (mx - mn) / mx > 0.45 else { continue }  // saturated strokes only
            r += pr; g += pg; b += pb; n += 1
        }
        guard n > Double(px.count / 4) * 0.04 else { return nil }
        return CGColor(srgbRed: r / n / 255, green: g / n / 255, blue: b / n / 255, alpha: 1)
    }
}

extension CGImage {
    /// Loads an image file at full resolution.
    public static func load(_ url: URL) -> CGImage? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        return CGImageSourceCreateImageAtIndex(source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary)
    }

    /// Writes PNG or JPEG (by extension) to `url`.
    @discardableResult
    public func write(to url: URL, jpegQuality: CGFloat = 0.92) -> Bool {
        let jpeg = ["jpg", "jpeg"].contains(url.pathExtension.lowercased())
        let type = (jpeg ? "public.jpeg" : "public.png") as CFString
        guard let dest = CGImageDestinationCreateWithURL(url as CFURL, type, 1, nil) else { return false }
        let options = jpeg ? [kCGImageDestinationLossyCompressionQuality: jpegQuality] as CFDictionary : nil
        CGImageDestinationAddImage(dest, self, options)
        return CGImageDestinationFinalize(dest)
    }
}

/// Automatic layouts by everything they depend on. One per renderer: a new clean image (re-erase)
/// comes with a new renderer, so nothing stale is reused.
final class LayoutMemo: @unchecked Sendable {
    struct Key: Hashable {
        let region: ReviewRegion  // its typeset reduced to what the automatic layout reads
        let text: String
        let file: String
        let offsetY: Int
        let width: Int
        let clean: ObjectIdentifier
        let original: ObjectIdentifier?
        let fonts: Typesetter.Fonts
        let defaults: TypesetDefaults
    }

    /// The measurements a size change does not touch (corner scaling): the SFX lettering on the
    /// original, the bubble's shape on the clean image.
    struct InkKey: Hashable {
        let id: String
        let box: Box
        let file: String
        let direction: String?
        let stacked: Bool
        let clean: ObjectIdentifier
        let original: ObjectIdentifier
    }

    struct MaskKey: Hashable {
        let file: String
        let bubble: Box
        let seed: Box
        let clean: ObjectIdentifier
    }

    private let lock = NSLock()
    private var store: [Key: Typesetter.Layout] = [:]
    private var inks: [InkKey: InkShape?] = [:]
    private var masks: [MaskKey: BubbleMask?] = [:]

    func ink(_ key: InkKey, _ make: () -> InkShape?) -> InkShape? {
        if let hit = lock.withLock({ inks[key] }) { return hit }
        let made = make()
        lock.withLock {
            if inks.count > 400 { inks.removeAll() }
            inks[key] = .some(made)
        }
        return made
    }

    func mask(_ key: MaskKey, _ make: () -> BubbleMask?) -> BubbleMask? {
        if let hit = lock.withLock({ masks[key] }) { return hit }
        let made = make()
        lock.withLock {
            if masks.count > 400 { masks.removeAll() }
            masks[key] = .some(made)
        }
        return made
    }

    func get(_ key: Key) -> Typesetter.Layout? { lock.withLock { store[key] } }

    func set(_ key: Key, _ layout: Typesetter.Layout) {
        lock.withLock {
            if store.count > 800 { store.removeAll() }
            store[key] = layout
        }
    }
}
