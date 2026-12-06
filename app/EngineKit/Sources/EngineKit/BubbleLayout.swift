import CoreGraphics
import CoreText
import Foundation

/// The inside of a speech bubble, found on the clean image (text already erased, so the inside
/// is one flat colour): a flood fill from the text's centre, bounded by the bubble's box.
///
/// Lettering then follows the real outline: every line gets the width the bubble has at its own
/// height (as the reference typesetters do), and the block is centred on the bubble, not on its
/// bounding box — irregular and cloud-shaped bubbles no longer push the text to one side.
public final class BubbleMask: Sendable {
    /// Strip-pixel rectangle covered by the grid.
    public let frame: CGRect
    let columns: Int
    let rows: Int
    let cells: [Bool]  // row-major, true = inside the bubble

    init(frame: CGRect, columns: Int, rows: Int, cells: [Bool]) {
        self.frame = frame
        self.columns = columns
        self.rows = rows
        self.cells = cells
    }

    private var cell: CGSize { CGSize(width: frame.width / CGFloat(columns), height: frame.height / CGFloat(rows)) }

    /// Rows that contain bubble, as strip y (top, bottom).
    public var verticalExtent: (CGFloat, CGFloat) {
        var first = rows, last = -1
        for r in 0..<rows where (0..<columns).contains(where: { cells[r * columns + $0] }) {
            first = min(first, r)
            last = max(last, r)
        }
        guard last >= first else { return (frame.minY, frame.maxY) }
        return (frame.minY + CGFloat(first) * cell.height, frame.minY + CGFloat(last + 1) * cell.height)
    }

    /// Horizontal centre of the bubble's mass (strip x).
    public var centroidX: CGFloat {
        var sum: CGFloat = 0, n: CGFloat = 0
        for r in 0..<rows { for c in 0..<columns where cells[r * columns + c] { sum += CGFloat(c); n += 1 } }
        return n == 0 ? frame.midX : frame.minX + (sum / n + 0.5) * cell.width
    }

    /// The horizontal run inside the bubble across the band [y0, y1] that contains `x`
    /// (narrowest over the band's rows), or nil when the band leaves the bubble there.
    public func interval(y0: CGFloat, y1: CGFloat, around x: CGFloat) -> (CGFloat, CGFloat)? {
        let r0 = Int(((y0 - frame.minY) / cell.height).rounded(.down))
        let r1 = Int(((y1 - frame.minY) / cell.height).rounded(.up)) - 1
        guard r0 >= 0, r1 < rows, r0 <= r1 else { return nil }
        let cx = Int((x - frame.minX) / cell.width)
        var left = 0, right = columns - 1
        for r in r0...r1 {
            var c = min(max(cx, 0), columns - 1)
            if !cells[r * columns + c] {
                // The centre column is outside on this row: take the nearest inside cell.
                guard let nearest = (0..<columns).filter({ cells[r * columns + $0] }).min(by: { abs($0 - c) < abs($1 - c) })
                else { return nil }
                c = nearest
            }
            var l = c, rr = c
            while l > 0, cells[r * columns + l - 1] { l -= 1 }
            while rr < columns - 1, cells[r * columns + rr + 1] { rr += 1 }
            left = max(left, l)
            right = min(right, rr)
        }
        guard right >= left else { return nil }
        return (frame.minX + CGFloat(left) * cell.width, frame.minX + CGFloat(right + 1) * cell.width)
    }

    /// Flood-fills the bubble inside on the clean image. Nil when the result does not look like a
    /// bubble (leaked into the art, or tiny): the caller then falls back to the ellipse.
    public static func detect(
        clean: CGImage, slice: StripSlice, bubble: CGRect, seed: CGPoint
    ) -> BubbleMask? {
        let window = bubble.insetBy(dx: -bubble.width * 0.04, dy: -bubble.height * 0.04)
        let native = CGRect(
            x: window.minX / slice.scale, y: (window.minY - CGFloat(slice.offsetY)) / slice.scale,
            width: window.width / slice.scale, height: window.height / slice.scale
        ).intersection(CGRect(x: 0, y: 0, width: clean.width, height: clean.height)).integral
        guard native.width > 8, native.height > 8, let crop = clean.cropping(to: native) else { return nil }
        let f = min(1, 180 / max(native.width, native.height))
        let w = max(8, Int(native.width * f)), h = max(8, Int(native.height * f))
        var px = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(
            data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        ctx.interpolationQuality = .medium
        ctx.draw(crop, in: CGRect(x: 0, y: 0, width: w, height: h))

        // Back to strip pixels for the grid (x, y down).
        let stripFrame = CGRect(
            x: native.minX * slice.scale, y: CGFloat(slice.offsetY) + native.minY * slice.scale,
            width: native.width * slice.scale, height: native.height * slice.scale
        )
        let sx = Int((seed.x - stripFrame.minX) / stripFrame.width * CGFloat(w))
        let sy = Int((seed.y - stripFrame.minY) / stripFrame.height * CGFloat(h))
        guard sx >= 0, sx < w, sy >= 0, sy < h else { return nil }
        func rgb(_ x: Int, _ y: Int) -> (Int, Int, Int) {
            let i = (y * w + x) * 4
            return (Int(px[i]), Int(px[i + 1]), Int(px[i + 2]))
        }
        // The bubble colour: median of a small patch around the seed (robust to leftover specks).
        var patch: [(Int, Int, Int)] = []
        for dy in -2...2 { for dx in -2...2 {
            let x = min(max(sx + dx, 0), w - 1), y = min(max(sy + dy, 0), h - 1)
            patch.append(rgb(x, y))
        } }
        let fill = (patch.map(\.0).sorted()[12], patch.map(\.1).sorted()[12], patch.map(\.2).sorted()[12])
        func similar(_ x: Int, _ y: Int) -> Bool {
            let (r, g, b) = rgb(x, y)
            return abs(r - fill.0) + abs(g - fill.1) + abs(b - fill.2) <= 60
        }
        var cells = [Bool](repeating: false, count: w * h)
        var stack = [(sx, sy)]
        cells[sy * w + sx] = true
        var count = 0, touchesEdge = 0
        while let (x, y) = stack.popLast() {
            count += 1
            if x == 0 || y == 0 || x == w - 1 || y == h - 1 { touchesEdge += 1 }
            for (nx, ny) in [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
            where nx >= 0 && ny >= 0 && nx < w && ny < h && !cells[ny * w + nx] && similar(nx, ny) {
                cells[ny * w + nx] = true
                stack.append((nx, ny))
            }
        }
        // A bubble fills a good part of its box and stays inside its outline: a fill that runs
        // along the window's border has leaked into the background.
        let fraction = Double(count) / Double(w * h)
        if ProcessInfo.processInfo.environment["COMIC_DEBUG_BUBBLE"] != nil {
            print("BUBBLE", Int(bubble.minY), "fill", String(format: "%.2f", fraction), "edge", touchesEdge, "of", 2 * (w + h),
                  "seed", fill)
        }
        guard fraction > 0.3, Double(touchesEdge) < Double(2 * (w + h)) * 0.25 else { return nil }
        // Close small holes (leftover specks, the bubble's own outline nicks) row by row.
        for y in 0..<h {
            guard let l = (0..<w).first(where: { cells[y * w + $0] }), let r = (0..<w).last(where: { cells[y * w + $0] })
            else { continue }
            var x = l
            while x <= r {
                if !cells[y * w + x] {
                    var e = x
                    while e <= r, !cells[y * w + e] { e += 1 }
                    if e - x <= max(2, w / 25) { for k in x..<e { cells[y * w + k] = true } }
                    x = e
                } else { x += 1 }
            }
        }
        return BubbleMask(frame: stripFrame, columns: w, rows: h, cells: cells)
    }
}

extension Typesetter {
    /// Text cut after every pause mark (…，。！？), each piece with the marks that follow it.
    static func phrases(_ text: String) -> [String] {
        var out: [String] = []
        var current = ""
        let chars = Array(text)
        for (i, ch) in chars.enumerated() {
            current.append(ch)
            let next = i + 1 < chars.count ? chars[i + 1] : nil
            if pauseMarks.contains(ch), next.map({ !pauseMarks.contains($0) && !noLineStart.contains($0) }) ?? false {
                out.append(current)
                current = ""
            }
        }
        if !current.isEmpty { out.append(current) }
        return out
    }

    /// Every way to cut `n` items into `parts` consecutive non-empty groups (index ranges), for small n.
    static func splits(_ n: Int, into parts: Int) -> [[ClosedRange<Int>]] {
        guard parts >= 1, parts <= n, n <= 12 else { return [] }
        if parts == 1 { return [[0...(n - 1)]] }
        var out: [[ClosedRange<Int>]] = []
        func go(_ start: Int, _ left: Int, _ acc: [ClosedRange<Int>]) {
            if left == 1 { out.append(acc + [start...(n - 1)]); return }
            guard start < n - left + 1 else { return }
            for end in start...(n - left) { go(end + 1, left - 1, acc + [start...end]) }
        }
        go(0, parts, [])
        return out
    }

    /// Lettering inside a bubble's real shape: for every line count, the largest size whose
    /// balanced lines fit the bubble's width at each line's height; then the best of those
    /// (largest size; no 1–2 character tail lines; a block shaped like the bubble).
    public func layoutInBubble(
        text: String, mask: BubbleMask, style: Style, cap: CGFloat, exactSize: Bool = false
    ) -> Layout? {
        var source = verbatim ? text : Self.normalize(text)
        if !verbatim { source = source.replacingOccurrences(of: "……", with: "…") }  // one ellipsis, as scanlations do
        let paragraphs = self.paragraphs(of: source)
        let joined = paragraphs.joined()
        guard !joined.isEmpty else { return nil }
        let (top, bottom) = mask.verticalExtent
        let height = bottom - top
        let axis = mask.centroidX
        let bubbleWidth = mask.frame.width
        let margin: (CGFloat) -> CGFloat = { max(2, ceil($0 * 0.12)) }

        struct Candidate {
            let size: CGFloat
            let lines: [String]
            let centers: [CGFloat]
            let blockTop: CGFloat
            let score: CGFloat
        }

        func attempt(size: CGFloat, count: Int) -> Candidate? {
            let lineHeight = size * lineSpacing
            let block = CGFloat(count) * lineHeight
            guard block <= height - 2 * margin(size) else { return nil }
            let blockTop = top + (height - block) / 2
            var limits: [(CGFloat, CGFloat)] = []
            for i in 0..<count {
                let y0 = blockTop + CGFloat(i) * lineHeight + (lineHeight - size) / 2
                guard let run = mask.interval(y0: y0, y1: y0 + size, around: axis) else { return nil }
                let m = margin(size)
                guard run.1 - run.0 - 2 * m > size else { return nil }
                limits.append((run.0 + m, run.1 - m))
            }
            // Even lines: shrink every limit together until one more shrink needs another line.
            func wrapped(_ factor: CGFloat) -> [String] {
                wrap(joined, size: size, style: style) { i in
                    let l = limits[min(i, count - 1)]
                    return (l.1 - l.0) * factor
                }
            }
            func fitsLimits(_ lines: [String]) -> Bool {
                lines.count <= count && lines.enumerated().allSatisfy { i, line in
                    self.width(of: line, size: size, style: style) <= limits[i].1 - limits[i].0
                }
            }
            var options: [[String]] = []
            if paragraphs.count > 1 {
                // The text's line breaks are hard (a list in a box, 2화 #62): each paragraph starts a
                // line and wraps only within itself, on the lines the bubble's shape allows.
                var lines: [String] = []
                for paragraph in paragraphs {
                    let offset = lines.count
                    let limit = { (i: Int) -> CGFloat in
                        let l = limits[min(offset + i, count - 1)]
                        return l.1 - l.0
                    }
                    lines += destub(wrap(paragraph, size: size, style: style, limit: limit), size: size, style: style, limit: limit)
                }
                guard fitsLimits(lines) else { return nil }
                options.append(lines)
            }
            var even = wrapped(1)
            if paragraphs.count == 1, fitsLimits(even) {
                var lo: CGFloat = 0.2, hi: CGFloat = 1
                for _ in 0..<10 {
                    let mid = (lo + hi) / 2
                    let lines = wrapped(mid)
                    if fitsLimits(lines) { even = lines; hi = mid } else { lo = mid }
                }
                options.append(even)
            }
            // Breaking only after punctuation (啊…/美度小姐…), when the phrases fit the lines.
            let phrases = Self.phrases(joined)
            if paragraphs.count == 1, phrases.count > 1 {
                for split in Self.splits(phrases.count, into: count) {
                    let lines = split.map { phrases[$0].joined() }
                    if fitsLimits(lines) { options.append(lines) }
                }
            }
            for option in options {  // a lone character mended, when the bubble allows it
                let mended = destub(option, size: size, style: style) { i in limits[min(i, count - 1)].1 - limits[min(i, count - 1)].0 }
                if mended != option, fitsLimits(mended) { options.append(mended) }
            }
            guard !options.isEmpty else { return nil }
            func penalties(_ lines: [String]) -> CGFloat {
                let mid = lines.dropLast().filter { !($0.last.map { Self.pauseMarks.contains($0) } ?? true) }.count
                let tail = lines.count > 1 && (lines.last?.count ?? 0) <= 2 && joined.count > 4 ? 1 : 0
                let stubs = lines.count > 1 ? lines.enumerated().filter { Self.isStub($1, leading: $0 == 0) }.count : 0
                return 0.09 * CGFloat(mid) + 0.12 * CGFloat(tail) + 0.25 * CGFloat(stubs)
            }
            let best = options.min { penalties($0) < penalties($1) }!
            // Recentre the block on the lines actually used.
            let used = best.count
            let usedTop = top + (height - CGFloat(used) * lineHeight) / 2
            var centers: [CGFloat] = []
            for i in 0..<used {
                let y0 = usedTop + CGFloat(i) * lineHeight + (lineHeight - size) / 2
                let run = mask.interval(y0: y0, y1: y0 + size, around: axis) ?? (limits[min(i, count - 1)].0, limits[min(i, count - 1)].1)
                centers.append((run.0 + run.1) / 2)
            }
            // A single character alone on a line (对|不起…, 说不定欧巴|他…) reads as a mistake: a
            // somewhat smaller one-line or better-broken block is preferred.
            let lonely = best.count > 1 ? best.filter { $0.filter { !Self.noLineStart.contains($0) }.count <= 1 }.count : 0
            let blockWidth = best.map { self.width(of: $0, size: size, style: style) }.max() ?? 0
            let aspect = abs(log(max(blockWidth, 1) / (CGFloat(used) * lineHeight) / (bubbleWidth / height * 0.85)))
            // Breaks inside a phrase (现在够|了吧, 美|度小姐) read badly: scanlations break after
            // punctuation; stub lines (one or two characters) look like mistakes.
            let score = size * (1 - penalties(best) - 0.12 * CGFloat(lonely) - 0.04 * min(aspect, 2))
            return Candidate(size: size, lines: best, centers: centers, blockTop: usedTop, score: score)
        }

        var best: Candidate?
        var firstFit: CGFloat?
        var size = floor(cap)
        while size >= minFontSize {
            // Never trade more than 25% for shape, 40% to get rid of a lone character (对|不起…).
            let lone = best.map { $0.lines.count > 1 && $0.lines.enumerated().contains { Self.isStub($1, leading: $0 == 0) } } ?? false
            if let first = firstFit, size < first * (lone ? 0.6 : 0.75) { break }
            if exactSize, size < floor(cap) { break }  // a size the user chose: that size or nothing
            let maxLines = max(1, Int(height / (size * lineSpacing)))
            for count in 1...min(maxLines, 12) {
                if let c = attempt(size: size, count: count), c.score > (best?.score ?? 0) { best = c }
            }
            if best != nil, firstFit == nil { firstFit = size }
            size -= 1
        }
        guard let chosen = best else { return nil }
        let lineHeight = chosen.size * lineSpacing
        let area = CGRect(
            x: mask.frame.minX, y: chosen.blockTop, width: mask.frame.width,
            height: CGFloat(chosen.lines.count) * lineHeight
        )
        var result = Layout(area: area, fontSize: chosen.size, lines: chosen.lines, style: style, lineHeight: lineHeight)
        result.lineCenters = chosen.centers
        return result
    }
}
