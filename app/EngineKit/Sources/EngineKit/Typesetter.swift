import CoreGraphics
import CoreText
import Foundation
import NaturalLanguage

/// Lays out and draws translations into strip regions with CoreText.
///
/// One renderer for preview and export, so what the reviewer sees is what gets exported.
/// All geometry is in strip pixels; callers translate the context for the slice they draw.
public struct Typesetter: Sendable {
    /// Draw text exactly as written (a translation a person saved): no punctuation rewriting.
    /// Only line breaks are chosen by the layout. Automatic translations are normalised.
    public var verbatim = false

    public struct Style: Sendable, Equatable {
        public var fontName: String
        public var fill: CGColor
        public var stroke: CGColor?
        /// Stroke width as a fraction of the font size.
        public var strokeRatio: CGFloat
        /// Hand-drawn feel 0…1: each character turned, scaled and nudged a little (the same way on
        /// every render), so a repeated 呜呜呜 does not look stamped.
        public var jitter: CGFloat

        public init(fontName: String, fill: CGColor, stroke: CGColor?, strokeRatio: CGFloat, jitter: CGFloat = 0) {
            self.fontName = fontName
            self.fill = fill
            self.stroke = stroke
            self.strokeRatio = strokeRatio
            self.jitter = jitter
        }

        public static func == (a: Style, b: Style) -> Bool {
            a.fontName == b.fontName && a.fill == b.fill && a.stroke == b.stroke && a.strokeRatio == b.strokeRatio
                && a.jitter == b.jitter
        }
    }

    /// The outline text must stay inside: bubbles are roughly elliptical, so lines near the top
    /// and bottom get narrower (the text forms a lozenge, like hand lettering).
    public enum Shape: Sendable, Equatable { case rect, ellipse }

    public struct Layout: Sendable {
        public var area: CGRect
        public var fontSize: CGFloat
        public var lines: [String]
        public var style: Style
        public var lineHeight: CGFloat
        /// Radians, around the area's centre (strip coordinates, y down): SFX follow the original tilt.
        public var rotation: CGFloat = 0
        /// Shift successive lines sideways, like hand-lettered SFX stacked diagonally.
        public var stagger: CGFloat = 0
        /// Per-line horizontal centres (strip x) inside an irregular bubble; nil = the area's centre.
        public var lineCenters: [CGFloat]? = nil
    }

    /// PostScript names of the fonts for dialogue/captions and for SFX.
    public struct Fonts: Sendable, Hashable, Codable {
        public var dialogue: String
        /// Action SFX drawn in saturated colour (磨蹭, 舔舐): a heavy brush or bold face.
        public var sfx: String
        /// Soft SFX in grey or black (breathing, 哈啊): a lighter handwritten face.
        public var sfxSoft: String

        public init(dialogue: String, sfx: String, sfxSoft: String? = nil) {
            self.dialogue = dialogue
            self.sfx = sfx
            self.sfxSoft = sfxSoft ?? sfx
        }

        /// Fonts that ship with macOS and cover simplified Chinese.
        public static let standard = Fonts(
            dialogue: "PingFangSC-Regular", sfx: "STKaitiSC-Black", sfxSoft: "HanziPenSC-W5"
        )  // closest to the reference scanlations: plain dialogue, brush action SFX, marker-pen soft SFX
    }

    public static let dialogueFont = Fonts.standard.dialogue
    public var fonts = Fonts.standard

    public var minFontSize: CGFloat = 12
    /// Hard ceiling; the per-region ceiling comes from `fontCeiling(for:)`.
    public var maxFontSize: CGFloat = 220
    public static let sfxMaxFontSize: CGFloat = 400
    public static let sfxSoftJitter: CGFloat = 0.6
    public static let sfxActionJitter: CGFloat = 0.3
    public var lineSpacing: CGFloat = 1.22  // line height / font size

    public init() {}

    // MARK: Area

    /// Where text may go. Bubbles: a rectangle inscribed in the (roughly elliptical) bubble, never
    /// smaller than the detected text box. Free text and SFX: the text box itself.
    public static func textArea(for region: ReviewRegion) -> CGRect { textFrame(for: region).area }

    /// Area plus shape. Bubbles: the ellipse inscribed in the bubble box, shrunk by a margin so the
    /// text keeps clear of the outline. Other regions: the text box.
    public static func textFrame(for region: ReviewRegion) -> (area: CGRect, shape: Shape) {
        if region.kind == .bubble, let bubble = region.bubbleBox?.rect, region.sfxReading == nil, !region.sfxHint {
            return (bubble.insetBy(dx: bubble.width * bubbleMargin, dy: bubble.height * bubbleMargin), .ellipse)
        }
        return (legacyArea(for: region), .rect)
    }

    /// Fraction of the bubble box kept free on each side.
    public static let bubbleMargin: CGFloat = 0.1

    /// Dialogue in bubbles uses one size for the whole chapter, like scanlation lettering
    /// (about 4.6% of the page width), and only shrinks when a bubble is too small.
    public static let dialogueSizeRatio: CGFloat = 0.054  // measured on the reference scanlation
    /// Largest dialogue size when lettering in a bubble's real shape (about 60 px at 1000 px wide):
    /// scanlations letter big, short lines that fill the bubble.
    public static let bubbleSizeRatio: CGFloat = 0.06

    private static func legacyArea(for region: ReviewRegion) -> CGRect {
        if region.kind == .bubble, let bubble = region.bubbleBox?.rect, region.sfxReading == nil {
            // The largest axis-aligned rectangle inside an ellipse spans 1/√2 of each axis.
            let inset = bubble.insetBy(dx: bubble.width * 0.15, dy: bubble.height * 0.15)
            if let text = region.textBox?.rect { return inset.union(text).intersection(bubble) }
            return inset
        }
        return (region.textBox ?? region.bubbleBox ?? Box(x0: 0, y0: 0, x1: 1, y1: 1)).rect
    }

    // MARK: Fitting

    /// Keep the polish's own line breaks unless that costs more than this much of the font size.
    public var preferredLinesMinRatio: CGFloat = 0.7

    /// Font size and lines for `text` in `area`.
    ///
    /// Two candidates: the polish's line breaks (they fall on meaning pauses) and a re-wrap to the
    /// width. The polish's breaks win unless they force a font noticeably smaller than the re-wrap.
    public func layout(
        text: String, in area: CGRect, shape: Shape = .rect, style: Style, ceiling: CGFloat? = nil
    ) -> Layout {
        var setter = self
        if let ceiling { setter.maxFontSize = max(minFontSize, min(maxFontSize, ceiling)) }
        return setter.fitLayout(text: verbatim ? text : Self.normalize(text), in: area, shape: shape, style: style)
    }

    /// A layout at a size the user chose: lines re-wrapped to the area at that size, overflowing
    /// rather than shrinking (the user decides).
    public func layout(
        text: String, in area: CGRect, shape: Shape = .rect, style: Style, fixedSize size: CGFloat, lineSpacing: CGFloat? = nil
    ) -> Layout {
        var setter = self
        if let lineSpacing { setter.lineSpacing = lineSpacing }
        let normalized = verbatim ? text : Self.normalize(text)
        let paragraphs = self.paragraphs(of: normalized)
        let lines: [String]
        if paragraphs.count > 1 {
            lines = setter.hardWrap(paragraphs, size: size, width: max(area.width, size), style: style)
        } else {
            let joined = paragraphs.joined()
            lines = setter.wrap(joined, size: size, area: area, shape: shape, style: style)
                ?? setter.wrap(joined, size: size, width: max(area.width, size), style: style)
        }
        return Layout(area: area, fontSize: size, lines: lines, style: style, lineHeight: size * setter.lineSpacing)
    }

    /// Comic punctuation: runs of ！？ become compact half-width marks (full-width ones leave wide
    /// gaps), and three-dot ellipses become …… .
    static func normalize(_ text: String) -> String {
        var out = ""
        var run = ""
        func flush() {
            if run.count >= 2 {
                out += run.map { $0 == "！" ? "!" : $0 == "？" ? "?" : $0 }.map(String.init).joined()
            } else {
                out += run
            }
            run = ""
        }
        for ch in text {
            if "！？!?".contains(ch) { run.append(ch) } else { flush(); out.append(ch) }
        }
        flush()
        return out.replacingOccurrences(of: "...", with: "……").replacingOccurrences(of: "…………", with: "……")
    }

    /// Width available to line `index` of `count` lines at `size`.
    func lineLimit(_ index: Int, of count: Int, size: CGFloat, area: CGRect, shape: Shape) -> CGFloat {
        guard shape == .ellipse else { return area.width }
        let lineHeight = size * lineSpacing
        let top = area.midY - CGFloat(count) * lineHeight / 2 + CGFloat(index) * lineHeight
        let glyphTop = top + (lineHeight - size) / 2, glyphBottom = glyphTop + size
        let a = area.width / 2, b = area.height / 2
        let dy = max(abs(glyphTop - area.midY), abs(glyphBottom - area.midY))
        guard dy < b else { return 0 }
        return 2 * a * (1 - (dy / b) * (dy / b)).squareRoot()
    }

    private func fits(_ lines: [String], size: CGFloat, area: CGRect, shape: Shape, style: Style) -> Bool {
        guard CGFloat(lines.count) * size * lineSpacing <= area.height else { return false }
        return lines.enumerated().allSatisfy { i, line in
            width(of: line, size: size, style: style) <= lineLimit(i, of: lines.count, size: size, area: area, shape: shape)
        }
    }

    /// Wraps for a shape: tries 1, 2, 3… lines, each with its own width, and keeps the first that fits.
    func wrap(_ text: String, size: CGFloat, area: CGRect, shape: Shape, style: Style) -> [String]? {
        scoredWrap(text, size: size, area: area, shape: shape, style: style)?.lines
    }

    /// The wrap plus a badness score (lower is better; 0 for rectangles).
    func scoredWrap(
        _ text: String, size: CGFloat, area: CGRect, shape: Shape, style: Style
    ) -> (lines: [String], score: CGFloat)? {
        if shape == .rect {
            let lines = wrap(text, size: size, width: area.width, style: style)
            return fits(lines, size: size, area: area, shape: shape, style: style) ? (lines, 0) : nil
        }
        let maxLines = Int(area.height / (size * lineSpacing))
        guard maxLines >= 1 else { return nil }
        // Like scanlation lettering: of all line counts that fit, take the balanced block whose
        // shape best matches the bubble (a bit narrower than it), not the widest first fit.
        let target = area.width / area.height * blockAspectBias
        var best: (lines: [String], score: CGFloat)?
        for count in 1...maxLines {
            guard var lines = balanced(text, count: count, size: size, area: area, style: style) else { continue }
            let mended = destub(lines, size: size, style: style) { i in
                lineLimit(i, of: lines.count, size: size, area: area, shape: .ellipse)
            }
            if fits(mended, size: size, area: area, shape: .ellipse, style: style) { lines = mended }
            let blockWidth = lines.map { width(of: $0, size: size, style: style) }.max() ?? 0
            let blockHeight = CGFloat(lines.count) * size * lineSpacing
            var score = abs(log(max(blockWidth, 1) / blockHeight / target))
            if lines.count > 1 {  // stubs: 1–2 character lines look like mistakes
                score += 0.4 * CGFloat(lines.filter { $0.filter { !Self.noLineStart.contains($0) }.count <= 1 || $0.count <= 2 }.count)
                score += 1.0 * CGFloat(lines.enumerated().filter { Self.isStub($1, leading: $0 == 0) }.count)  // a lone character
            }
            if lines.count > 1, CGFloat(text.count) / CGFloat(lines.count) < 3.5 { score += 1.5 }  // too choppy
            // Lines that end on a pause (，。！？…) read naturally.
            let pauses = lines.dropLast().filter { $0.last.map { Self.pauseMarks.contains($0) } ?? false }.count
            if lines.count > 1 { score -= 0.25 * CGFloat(pauses) / CGFloat(lines.count - 1) }
            if best == nil || score < best!.score { best = (lines, score) }
        }
        return best
    }

    /// Text block width/height relative to the bubble's: scanlations letter a narrower block.
    public var blockAspectBias: CGFloat = 0.8
    /// How far below the chapter size a bubble may go to get a better-shaped block.
    public var bubbleShrinkLimit: CGFloat = 0.85

    /// The most even wrap into at most `count` lines: shrinks every line's width limit together
    /// until one more shrink would need an extra line.
    private func balanced(_ text: String, count: Int, size: CGFloat, area: CGRect, style: Style) -> [String]? {
        func attempt(_ factor: CGFloat) -> [String] {
            wrap(text, size: size, style: style) { i in
                factor * lineLimit(min(i, count - 1), of: count, size: size, area: area, shape: .ellipse)
            }
        }
        let full = attempt(1)
        guard full.count <= count, fits(full, size: size, area: area, shape: .ellipse, style: style) else { return nil }
        var lo: CGFloat = 0.15, hi: CGFloat = 1
        var best = full
        for _ in 0..<12 {
            let mid = (lo + hi) / 2
            let lines = attempt(mid)
            if lines.count <= count, fits(lines, size: size, area: area, shape: .ellipse, style: style) {
                best = lines
                hi = mid
            } else {
                lo = mid
            }
        }
        return best
    }

    /// The largest font a region should use: dialogue never outgrows the original lettering
    /// (text-box height ÷ source lines), SFX and captions may fill their box like the original art.
    public static func fontCeiling(for region: ReviewRegion) -> CGFloat {
        let isSfx = region.kind == .sfx || region.sfxHint || region.sfxReading != nil
        guard let box = region.textBox?.rect else { return 72 }
        if isSfx || region.kind == .text { return box.height * 0.95 }
        // Detector boxes have padding: the original glyphs are about 70% of a line's share of the box.
        let lines = max(1, (region.sourceText ?? "").split(separator: "\n").count)
        return max(24, box.height / CGFloat(lines) * 0.72)
    }

    /// The translation's own lines. A line break in the text is kept: a list, a heading over its
    /// items (<发病原因！> 1. … 2. … 3. …, 2화 #62) read wrong once joined and re-wrapped (2026-11-08).
    static func paragraphs(_ text: String) -> [String] {
        text.split(separator: "\n", omittingEmptySubsequences: true).map(String.init)
    }

    /// The text's line breaks to keep. The polish follows the Korean's breaks, which can leave one
    /// character alone (我\n吃点东西…, 嗯，\n当然啦。): such a line joins the next one (the last
    /// one joins the previous). A person's own text keeps every break.
    func paragraphs(of text: String) -> [String] {
        var parts = Self.paragraphs(text)
        guard !verbatim, parts.count > 1 else { return parts }
        var i = 0
        while i < parts.count, parts.count > 1 {
            if Self.isStub(parts[i], leading: i == 0) {
                if i + 1 < parts.count {
                    parts[i + 1] = parts[i] + parts[i + 1]
                } else {
                    parts[i - 1] += parts[i]
                }
                parts.remove(at: i)
            } else {
                i += 1
            }
        }
        return parts
    }

    /// A line holding a single Chinese character (with or without punctuation): 对, 我, 他……
    /// A first line that pauses (啊…/美度小姐…, 嗯，/当然啦。, 我……/醉得那么厉害吗？) is the
    /// scanlation's own way of lettering a hesitation, not a stub.
    static func isStub(_ line: String, leading: Bool = false) -> Bool {
        let han = line.filter { $0.unicodeScalars.allSatisfy(\.properties.isIdeographic) }
        guard han.count == 1, !line.contains(where: { $0.isNumber || ($0.isLetter && !han.contains($0)) }) else { return false }
        if leading, let last = line.last, pauseMarks.contains(last) { return false }
        return true
    }

    /// The lines with a lone character mended: the word before it moves down (全都是因为|我… →
    /// 全都是|因为我…), or a lone first line takes the next word (那…|这里怎么样？ → 那…这里|怎么样？),
    /// when the result still fits `limit(i)` (line i's width) and leaves no new lone line.
    func destub(_ lines: [String], size: CGFloat, style: Style, limit: (Int) -> CGFloat) -> [String] {
        var out = lines
        guard out.count > 1 else { return out }
        func lone(_ i: Int) -> Bool { Self.isStub(out[i], leading: i == 0) }
        for i in out.indices where lone(i) {
            if i > 0 {
                // Only a whole word of two or more characters moves: a lone character may belong to
                // a name the segmenter does not know (小、小多律 must not lose its 律).
                let units = Self.segments(out[i - 1])
                guard units.count > 1, let last = units.last, last.count >= 2 else { continue }
                let prev = String(out[i - 1].dropLast(last.count)), next = last + out[i]
                if width(of: next, size: size, style: style) <= limit(i), !Self.isStub(prev, leading: i - 1 == 0) {
                    out[i - 1] = prev
                    out[i] = next
                }
            } else {
                let units = Self.segments(out[1])
                guard units.count > 1, let first = units.first, first.count >= 2 else { continue }
                let head = out[0] + first, rest = String(out[1].dropFirst(first.count))
                if width(of: head, size: size, style: style) <= limit(0), !Self.isStub(rest) {
                    out[0] = head
                    out[1] = rest
                }
            }
        }
        return out
    }


    /// Each paragraph on its own lines, wrapped only within itself when too wide.
    func hardWrap(_ paragraphs: [String], size: CGFloat, width: CGFloat, style: Style) -> [String] {
        paragraphs.flatMap { paragraph in
            destub(wrap(paragraph, size: size, width: width, style: style), size: size, style: style) { _ in width }
        }
    }

    private func fitLayout(text: String, in area: CGRect, shape: Shape, style: Style) -> Layout {
        let preferred = paragraphs(of: text)
        if preferred.count > 1 {
            // The text's line breaks are hard: the largest size at which every paragraph, wrapped
            // within itself where needed, fits the shape.
            let lineLimitWidth = area.width
            if let size = largestSize(area: area, fits: { size in
                fits(hardWrap(preferred, size: size, width: lineLimitWidth, style: style), size: size, area: area, shape: shape, style: style)
            }) {
                let lines = hardWrap(preferred, size: size, width: lineLimitWidth, style: style)
                return Layout(area: area, fontSize: size, lines: lines, style: style, lineHeight: size * lineSpacing)
            }
            let lines = hardWrap(preferred, size: minFontSize, width: area.width, style: style)
            return Layout(area: area, fontSize: minFontSize, lines: lines, style: style, lineHeight: minFontSize * lineSpacing)
        }
        let joined = preferred.joined()
        let keep = largestSize(area: area) { size in
            fits(preferred, size: size, area: area, shape: shape, style: style)
        }
        var rewrap = largestSize(area: area) { size in
            wrap(joined, size: size, area: area, shape: shape, style: style) != nil
        }
        // Bubbles: a slightly smaller size may letter much better (no stub lines, better shape).
        if shape == .ellipse, let top = rewrap {
            var bestScore = CGFloat.infinity
            var size = top
            // A lone character at the top size (对|不起…) may take a smaller one-line block.
            let lone = (scoredWrap(joined, size: top, area: area, shape: shape, style: style)?.lines ?? [])
                .enumerated().contains { Self.isStub($1, leading: $0 == 0) }
            let floorRatio = lone ? 0.6 : bubbleShrinkLimit
            while size >= max(minFontSize, top * floorRatio) {
                if let (_, score) = scoredWrap(joined, size: size, area: area, shape: shape, style: style) {
                    let total = score + 4 * (1 - size / top)
                    if total < bestScore - 0.01 { (bestScore, rewrap) = (total, size) }
                }
                size -= 1
            }
        }
        let size: CGFloat
        let lines: [String]
        // In bubbles every line gets the same target size, so the polish's breaks only win at that size.
        // Bubbles ignore them: the balanced re-wrap (which also prefers pauses) letters better.
        if shape == .rect, let keep, keep >= (rewrap ?? 0) * preferredLinesMinRatio {
            (size, lines) = (keep, preferred)
        } else if let rewrap, let wrapped = wrap(joined, size: rewrap, area: area, shape: shape, style: style) {
            (size, lines) = (rewrap, wrapped)
        } else {  // does not fit even at the minimum size: overflow rather than drop text
            (size, lines) = (minFontSize, wrap(joined, size: minFontSize, width: area.width, style: style))
        }
        // A narrow, tall box (a vertical Korean line) gives one character per line at the largest
        // size: letter it in a squarer area around the same centre instead.
        let stubs = { (lines: [String]) in lines.enumerated().filter { Self.isStub($1, leading: $0 == 0) }.count }
        if shape == .rect, lines.count >= 2, stubs(lines) * 2 >= lines.count, area.height > area.width * 1.3 {
            let side = (area.width * area.height).squareRoot()
            let wider = CGRect(x: area.midX - side / 2, y: area.midY - side / 2, width: side, height: side)
            let retry = fitLayout(text: text, in: wider, shape: shape, style: style)
            if stubs(retry.lines) < stubs(lines) { return retry }
        }
        return Layout(area: area, fontSize: size, lines: lines, style: style, lineHeight: size * lineSpacing)
    }

    /// Largest size in [min, max] (1 px steps, scanning down) for which `fits` holds, or nil.
    ///
    /// A linear scan, not a bisection: with line wrapping the set of sizes that fit is not
    /// contiguous (one size can overflow where a slightly larger one wraps onto two lines).
    private func largestSize(area: CGRect, fits: (CGFloat) -> Bool) -> CGFloat? {
        var size = floor(min(maxFontSize, max(minFontSize, area.height)))
        while size >= minFontSize {
            if fits(size) { return size }
            size -= 1
        }
        return nil
    }

    /// Greedy character wrap for Chinese with kinsoku (禁则): no line starts with closing punctuation.
    /// When punctuation would have to start a line, the previous character moves down with it
    /// ("push-out"), so lines stay within the width instead of hanging punctuation outside it.
    func wrap(_ text: String, size: CGFloat, width maxWidth: CGFloat, style: Style) -> [String] {
        wrap(text, size: size, style: style) { _ in maxWidth }
    }

    static let noLineStart: Set<Character> = ["，", "。", "、", "！", "？", "…", "」", "』", "）", "：", "；", "~", "～", "—", "!", "?", "♡", "♥"]

    /// Greedy wrap where line `i` may be at most `limit(i)` wide, breaking only between words
    /// (Chinese word segmentation), so 已经 or 够了 are never torn apart. Falls back to the
    /// character wrap when a single word is wider than its line.
    func wrap(_ text: String, size: CGFloat, style: Style, limit: (Int) -> CGFloat) -> [String] {
        var lines: [String] = []
        var current = ""
        for unit in Self.segments(text) {
            let candidate = current + unit
            if current.isEmpty || width(of: candidate, size: size, style: style) <= limit(lines.count) {
                if current.isEmpty, unit.count > 1, width(of: unit, size: size, style: style) > limit(lines.count) {
                    return wrapCharacters(text, size: size, style: style, limit: limit)
                }
                current = candidate
                continue
            }
            if let cut = Self.pauseCut(in: current) {
                lines.append(String(current.prefix(cut)))
                current = String(current.dropFirst(cut)) + unit
            } else {
                lines.append(current)
                current = unit
            }
        }
        if !current.isEmpty { lines.append(current) }
        return lines
    }

    /// Words with trailing punctuation glued on (a line never starts with ，。！？…).
    static func segments(_ text: String) -> [String] {
        if let cached = SegmentCache.shared.get(text) { return cached }
        let tokenizer = NLTokenizer(unit: .word)
        tokenizer.setLanguage(.simplifiedChinese)
        tokenizer.string = text
        var parts: [String] = []
        var last = text.startIndex
        tokenizer.enumerateTokens(in: text.startIndex..<text.endIndex) { range, _ in
            if last < range.lowerBound { parts.append(String(text[last..<range.lowerBound])) }
            parts.append(String(text[range]))
            last = range.upperBound
            return true
        }
        if last < text.endIndex { parts.append(String(text[last...])) }
        var out: [String] = []
        for part in parts {
            // Punctuation (and its run) sticks to the word before it; a lone gap splits per character.
            var rest = Substring(part)
            while let first = rest.first, noLineStart.contains(first), !out.isEmpty {
                out[out.count - 1].append(first)
                rest = rest.dropFirst()
            }
            if !rest.isEmpty { out.append(String(rest)) }
        }
        SegmentCache.shared.set(text, out)
        return out
    }

    /// The character-by-character wrap with push-out kinsoku, for words longer than a line.
    func wrapCharacters(_ text: String, size: CGFloat, style: Style, limit: (Int) -> CGFloat) -> [String] {
        let noLineStart = Self.noLineStart
        var lines: [String] = []
        var current = ""
        for ch in text {
            let candidate = current + String(ch)
            if current.isEmpty || width(of: candidate, size: size, style: style) <= limit(lines.count) {
                current = candidate
                continue
            }
            if noLineStart.contains(ch), let cut = Self.pauseCut(in: current), cut < current.count {
                // Break at the earlier pause rather than tearing the last word off the line.
                lines.append(String(current.prefix(cut)))
                current = String(current.dropFirst(cut)) + String(ch)
            } else if noLineStart.contains(ch) {
                // Push-out: carry the last non-punctuation character (and anything after it) down.
                var carry = ""
                while let last = current.last, noLineStart.contains(last) {
                    carry = String(last) + carry
                    current.removeLast()
                }
                if let last = current.last, current.count > 1 {
                    current.removeLast()
                    lines.append(current)
                    current = String(last) + carry + String(ch)
                } else {
                    current = candidate  // a one-character line: nothing to push, let it overhang
                }
            } else if let cut = Self.pauseCut(in: current) {
                // Prefer breaking right after a pause mark (，、。！？…) once the line is half full,
                // so words like 死掉 are not split across lines.
                lines.append(String(current.prefix(cut)))
                current = String(current.dropFirst(cut)) + String(ch)
            } else {
                lines.append(current)
                current = String(ch)
            }
        }
        if !current.isEmpty { lines.append(current) }
        return lines
    }

    static let pauseMarks: Set<Character> = ["，", "、", "。", "！", "？", "；", "：", " ", "…", "!", "?", "～", "~"]

    /// Index just after the last pause mark in `line`, if it lies in the second half of the line.
    static func pauseCut(in line: String) -> Int? {
        let pauses = pauseMarks
        let chars = Array(line)
        guard chars.count >= 4 else { return nil }
        var i = chars.count - 1
        while i > 0 {
            if pauses.contains(chars[i - 1]), !pauses.contains(chars[i]) {
                return i * 2 >= chars.count ? i : nil
            }
            i -= 1
        }
        return nil
    }

    func width(of text: String, size: CGFloat, style: Style) -> CGFloat {
        let line = CTLineCreateWithAttributedString(attributed(text, size: size, style: style, forDrawing: false))
        return CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))
    }

    private func attributed(_ text: String, size: CGFloat, style: Style, forDrawing: Bool) -> CFAttributedString {
        let font = CTFontCreateWithName(style.fontName as CFString, size, nil)
        var attrs: [CFString: Any] = [kCTFontAttributeName: font]
        if forDrawing { attrs[kCTForegroundColorAttributeName] = style.fill }
        return CFAttributedStringCreate(nil, text as CFString, attrs as CFDictionary)
    }

    // MARK: Drawing

    /// Draws a layout into a context whose user space is strip pixels with y growing downwards.
    /// Width of `text` on one line in a font (the edge handles size a wrap width from it).
    public static func textWidth(_ text: String, fontName: String, size: CGFloat) -> CGFloat {
        let style = Style(fontName: fontName, fill: CGColor(gray: 0, alpha: 1), stroke: nil, strokeRatio: 0)
        return Typesetter().width(of: text, size: size, style: style)
    }

    /// Width of the widest line (with its stagger) and height of all lines: the text block as drawn.
    public func blockSize(_ layout: Layout) -> CGSize {
        var width: CGFloat = 0
        for (index, text) in layout.lines.enumerated() {
            let line = CTLineCreateWithAttributedString(attributed(text, size: layout.fontSize, style: layout.style, forDrawing: true))
            let w = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))
            let shift = abs(layout.stagger * (CGFloat(index) - CGFloat(layout.lines.count - 1) / 2))
            width = max(width, w + 2 * shift)
        }
        return CGSize(width: width, height: CGFloat(layout.lines.count) * layout.lineHeight)
    }

    public func draw(_ layout: Layout, in ctx: CGContext) {
        let total = CGFloat(layout.lines.count) * layout.lineHeight
        var baseline = layout.area.midY - total / 2
        let font = CTFontCreateWithName(layout.style.fontName as CFString, layout.fontSize, nil)
        let reference = CTLineCreateWithAttributedString(
            CFAttributedStringCreate(nil, "国" as CFString, [kCTFontAttributeName: font] as CFDictionary))
        let ink = CTLineGetBoundsWithOptions(reference, .useGlyphPathBounds)
        let inkMiddle = ink.isEmpty ? (CTFontGetAscent(font) - CTFontGetDescent(font)) / 2 : ink.midY
        ctx.saveGState()
        defer { ctx.restoreGState() }
        if layout.rotation != 0 {
            ctx.translateBy(x: layout.area.midX, y: layout.area.midY)
            ctx.rotate(by: layout.rotation)
            ctx.translateBy(x: -layout.area.midX, y: -layout.area.midY)
        }
        for (index, text) in layout.lines.enumerated() {
            let line = CTLineCreateWithAttributedString(attributed(text, size: layout.fontSize, style: layout.style, forDrawing: true))
            let w = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))
            let centre = layout.lineCenters.flatMap { $0.indices.contains(index) ? $0[index] : nil } ?? layout.area.midX
            let x = centre - w / 2 + layout.stagger * (CGFloat(index) - CGFloat(layout.lines.count - 1) / 2)
            // Centre the glyphs vertically in their line slot: on the real ink of a CJK character,
            // not on the font's ascent/descent (which differ a lot between fonts, e.g. 娃娃体).
            let y = baseline + layout.lineHeight / 2 + inkMiddle
            ctx.saveGState()
            // Flip locally: CoreText draws with y up.
            ctx.translateBy(x: x, y: y)
            ctx.scaleBy(x: 1, y: -1)
            // A translucent face over its outline: the inner half of the stroke must not show
            // through it, so both go into a layer where the face replaces what lies under it.
            let seeThrough = layout.style.stroke != nil && layout.style.fill.alpha < 1
            if seeThrough { ctx.beginTransparencyLayer(auxiliaryInfo: nil) }
            if layout.style.jitter > 0 {
                drawJittered(text, line: index, size: layout.fontSize, style: layout.style, inkMiddle: inkMiddle, in: ctx)
            } else {
                drawLine(line, style: layout.style, size: layout.fontSize, in: ctx)
            }
            if seeThrough { ctx.endTransparencyLayer() }
            ctx.restoreGState()
            baseline += layout.lineHeight
        }
    }

    /// Outline then face of one CoreText line at the text position (local space, y up).
    private func drawLine(_ line: CTLine, style: Style, size: CGFloat, in ctx: CGContext) {
        let seeThrough = style.stroke != nil && style.fill.alpha < 1
        ctx.saveGState()
        if let stroke = style.stroke {
            ctx.setLineJoin(.round)
            ctx.setLineWidth(size * style.strokeRatio * 2)  // half lies under the fill
            ctx.setStrokeColor(stroke)
            ctx.setTextDrawingMode(.stroke)
            ctx.textPosition = .zero
            CTLineDraw(line, ctx)
        }
        if seeThrough { ctx.setBlendMode(.copy) }
        ctx.setTextDrawingMode(.fill)
        ctx.textPosition = .zero
        CTLineDraw(line, ctx)
        ctx.restoreGState()
    }

    /// The line drawn character by character, each turned, scaled and nudged around its own centre
    /// by a fixed pseudo-random amount (the same on every render and in the export).
    private func drawJittered(_ text: String, line: Int, size: CGFloat, style: Style, inkMiddle: CGFloat, in ctx: CGContext) {
        var x: CGFloat = 0
        for (i, ch) in text.enumerated() {
            let glyph = CTLineCreateWithAttributedString(attributed(String(ch), size: size, style: style, forDrawing: true))
            let w = CGFloat(CTLineGetTypographicBounds(glyph, nil, nil, nil))
            defer { x += w }
            guard !ch.isWhitespace else { continue }
            let j = style.jitter
            let seed = UInt64(line &* 7919 &+ i &* 104_729) &+ UInt64(ch.unicodeScalars.first?.value ?? 0) &* 31
            func noise(_ k: UInt64) -> CGFloat {  // -1…1, splitmix64
                var z = seed &+ k &* 0x9E37_79B9_7F4A_7C15
                z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
                z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
                z ^= z >> 31
                return CGFloat(z % 20_001) / 10_000 - 1
            }
            ctx.saveGState()
            // Around the character's ink centre (local space: baseline at 0, y up).
            ctx.translateBy(x: x + w / 2 + noise(1) * size * 0.03 * j, y: inkMiddle + noise(2) * size * 0.07 * j)
            ctx.rotate(by: noise(3) * .pi / 180 * 9 * j)
            let scale = 1 + noise(4) * 0.12 * j
            ctx.scaleBy(x: scale, y: scale)
            ctx.translateBy(x: -w / 2, y: -inkMiddle)
            drawLine(glyph, style: style, size: size, in: ctx)
            ctx.restoreGState()
        }
    }

    // MARK: Styles

    /// Black on light bubbles; free text and SFX get a contrasting stroke against the cleaned artwork.
    public static func style(
        for region: ReviewRegion, background luminance: CGFloat, sfxColor: CGColor?, fonts: Fonts = .standard
    ) -> Style {
        let black = CGColor(gray: 0.08, alpha: 1), white = CGColor(gray: 1, alpha: 1)
        if region.kind == .bubble, !isSfx(region) {
            return luminance > 0.5
                ? Style(fontName: fonts.dialogue, fill: black, stroke: nil, strokeRatio: 0)
                : Style(fontName: fonts.dialogue, fill: white, stroke: nil, strokeRatio: 0)
        }
        if isSfx(region), let sfxColor {
            return Style(fontName: fonts.sfx, fill: sfxColor, stroke: white, strokeRatio: 0.09)
        }
        return luminance > 0.5
            ? Style(fontName: fonts.dialogue, fill: black, stroke: white, strokeRatio: 0.08)
            : Style(fontName: fonts.dialogue, fill: white, stroke: black, strokeRatio: 0.08)
    }

    public static func isSfx(_ region: ReviewRegion) -> Bool {
        region.kind == .sfx || region.sfxHint || region.sfxReading != nil
    }

    /// SFX lettered like the scanlation: the original's own colour (taken from the erased pixels),
    /// a white outline when the original had one, a heavy face for saturated action SFX and a
    /// lighter handwritten one for grey/black soft sounds.
    public static func sfxStyle(ink: InkShape, fonts: Fonts) -> Style {
        let white = CGColor(gray: 1, alpha: 1), dark = CGColor(gray: 0.1, alpha: 1)
        let font = ink.saturated ? fonts.sfx : fonts.sfxSoft
        // Hand-lettered look: soft SFX clearly, brush action SFX a little.
        let jitter = ink.saturated ? sfxActionJitter : sfxSoftJitter
        if ink.fillAlpha < 1 {  // translucent face, its own dark outline (opaque)
            return Style(fontName: font, fill: ink.fill.copy(alpha: ink.fillAlpha) ?? ink.fill,
                         stroke: ink.outline, strokeRatio: ink.outline == nil ? 0 : ink.outlineRatio, jitter: jitter)
        }
        if ink.lightText {
            return Style(fontName: font, fill: ink.fill, stroke: dark, strokeRatio: 0.08, jitter: jitter)
        }
        return Style(fontName: font, fill: ink.fill, stroke: ink.outlined ? white : nil, strokeRatio: 0.1, jitter: jitter)
    }

    /// SFX: the text set in the box spanned by the original lettering, turned to its angle.
    /// - Parameter sourceLength: syllables of the original (쾅탕탕탕 = 4), when known.
    /// - Parameter vertical: upright characters stacked downwards along the original's extent
    ///   (one per line in `text`), not a line turned to its angle.
    public func sfxLayout(text: String, ink: InkShape, style: Style, sourceLength: Int? = nil, vertical: Bool = false) -> Layout {
        if vertical { return verticalSfxLayout(text: text, ink: ink, style: style, sourceLength: sourceLength) }
        // Size from the original glyph height; the text may run longer than the original only as
        // much as it has more characters (Chinese SFX are often longer than the Korean, up to
        // half again), and trailing dots stay short like "…".
        let text = verbatim ? text : text.replacingOccurrences(of: "……", with: "…")
        let longest = text.split(separator: "\n").map { $0.filter { !$0.isWhitespace }.count }.max() ?? 1
        let stretch = sourceLength.map { min(1.5, max(1.05, 1.05 * CGFloat(longest) / CGFloat(max(1, $0)))) } ?? 1.5
        let local = CGRect(
            x: ink.center.x - ink.length * stretch / 2, y: ink.center.y - ink.thickness * 0.6,
            width: ink.length * stretch, height: ink.thickness * 1.2
        )
        let lineCount = max(1, text.split(separator: "\n").count)
        // Big lettering stays as big as the original (a 쾅탕탕탕 across the whole panel), past
        // the ceiling meant for dialogue.
        var setter = self
        setter.maxFontSize = max(maxFontSize, Self.sfxMaxFontSize)
        let ceiling = ink.thickness * 1.1 / CGFloat(lineCount)
        var result: Layout
        if lineCount == 1, !text.isEmpty {
            // One line, like the original (呜呜呜呜呜 along the slant, not folded in two): as big as
            // its length allows.
            let unit = max(1, setter.width(of: text, size: 100, style: style)) / 100
            let size = max(minFontSize, min(ceiling, setter.maxFontSize, local.width / unit))
            result = setter.layout(text: text, in: local.insetBy(dx: -size, dy: 0), style: style, fixedSize: size)
            result.area = local
        } else {
            result = setter.layout(text: text, in: local, style: style, ceiling: ceiling)
        }
        result.rotation = ink.angle
        if result.lines.count > 1 { result.stagger = result.fontSize * 0.6 }
        return result
    }
}

extension Typesetter {
    /// Upright SFX characters stacked down the column the original occupies (푸득 drawn as 푸 over 득).
    func verticalSfxLayout(text: String, ink: InkShape, style: Style, sourceLength: Int?) -> Layout {
        let count = max(1, text.split(separator: "\n").count)
        // The column runs along the original's long side, whatever angle the ink measured.
        let tall = max(ink.length, ink.thickness), wide = min(ink.length, ink.thickness)
        let stretch = sourceLength.map { min(1.5, max(1.05, 1.05 * CGFloat(count) / CGFloat(max(1, $0)))) } ?? 1.2
        let height = tall * stretch
        let area = CGRect(x: ink.center.x - wide * 0.6, y: ink.center.y - height / 2, width: wide * 1.2, height: height)
        var setter = self
        setter.maxFontSize = max(maxFontSize, Self.sfxMaxFontSize)
        setter.lineSpacing = 1.05
        let size = min(wide * 1.1, height / CGFloat(count) / setter.lineSpacing)
        var result = setter.layout(text: text, in: area, style: style, ceiling: size)
        result.rotation = 0
        result.stagger = 0
        return result
    }
}

/// Word segmentation is the slow part of a layout and the same text is wrapped hundreds of times.
final class SegmentCache: @unchecked Sendable {
    static let shared = SegmentCache()
    private let lock = NSLock()
    private var store: [String: [String]] = [:]

    func get(_ key: String) -> [String]? { lock.withLock { store[key] } }

    func set(_ key: String, _ value: [String]) {
        lock.withLock {
            if store.count > 4000 { store.removeAll() }
            store[key] = value
        }
    }
}

/// Where and how the original SFX lettering was drawn, measured from the erased pixels
/// (original vs clean image), all in strip coordinates.
public struct InkShape: Sendable {
    public var center: CGPoint
    /// Radians; 0 = horizontal. Positive turns clockwise on screen (y grows downwards).
    public var angle: CGFloat
    /// Extent along the text direction and across it.
    public var length: CGFloat
    public var thickness: CGFloat
    public var fill: CGColor
    public var saturated: Bool
    public var outlined: Bool
    /// Light letters on a dark background.
    public var lightText: Bool
    /// Translucent letters (a grey face over the artwork, 作品W2 1화): how opaque the face is,
    /// its dark opaque outline and that outline's width as a fraction of the font size.
    public var fillAlpha: CGFloat = 1
    public var outline: CGColor?
    public var outlineRatio: CGFloat = 0

    public init(
        center: CGPoint, angle: CGFloat, length: CGFloat, thickness: CGFloat, fill: CGColor,
        saturated: Bool, outlined: Bool, lightText: Bool
    ) {
        self.center = center
        self.angle = angle
        self.length = length
        self.thickness = thickness
        self.fill = fill
        self.saturated = saturated
        self.outlined = outlined
        self.lightText = lightText
    }
}
