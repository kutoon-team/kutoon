import CoreGraphics
import CoreText
import Foundation
import Testing
@testable import EngineKit

@Suite("Typesetter")
struct TypesetterTests {
    let style = Typesetter.Style(fontName: Typesetter.dialogueFont, fill: CGColor(gray: 0, alpha: 1), stroke: nil, strokeRatio: 0)

    /// A list in a caption box (作品W3 2화 #62): every item starts its own line, at any size.
    @Test func textLineBreaksAreKeptAtAnySize() {
        let text = "<发病原因！>\n1. 身体遭人羞辱带来的打击\n2. 性方面的创伤\n3. 由此导致的自信心下降等等……"
        let t = Typesetter()
        let area = CGRect(x: 0, y: 0, width: 1000, height: 460)
        for shape in [Typesetter.Shape.rect, .ellipse] {
            let fitted = t.layout(text: text, in: area, shape: shape, style: style)
            #expect(fitted.lines.first == "<发病原因！>")
            #expect(fitted.lines.contains { $0.hasPrefix("2.") } && fitted.lines.contains { $0.hasPrefix("3.") })
            #expect(!fitted.lines.contains { $0.contains("打击2") || $0.contains("创伤3") })
        }
        // A size the user chose: a long item wraps within itself, the items still start new lines.
        let fixed = t.layout(text: text, in: CGRect(x: 0, y: 0, width: 500, height: 460), style: style, fixedSize: 61)
        #expect(fixed.lines.first == "<发病原因！>")
        #expect(fixed.lines.filter { $0.hasPrefix("1.") || $0.hasPrefix("2.") || $0.hasPrefix("3.") }.count == 3)
        #expect(!fixed.lines.contains { $0.contains("打击2") || $0.contains("创伤3") })

        // Lines frozen from the old layout ran items together: dropped, the text's breaks win again.
        let frozen = TypesetStyle(lines: ["<发病原因！", ">1. ", "身体遭人羞辱带来的打击2. ", "性方面的创伤3. ", "由此导致的自信心下降等等……"])
        #expect(frozen.fixedLines(for: text) == nil)
        let good = TypesetStyle(lines: ["<发病原因！>", "1. 身体遭人羞辱", "带来的打击", "2. 性方面的创伤", "3. 由此导致的自信心下降等等……"])
        #expect(good.fixedLines(for: text) != nil)
    }

    @Test func keepsPreferredLinesWhenTheyFit() {
        let layout = Typesetter().layout(text: "美度啊，\n肉钱我给你放进去了。", in: CGRect(x: 0, y: 0, width: 440, height: 120), style: style)
        #expect(layout.lines == ["美度啊，", "肉钱我给你放进去了。"])
        #expect(layout.fontSize > 20)
    }

    @Test func rewrapsWhenALineIsTooWideAndNeverStartsWithPunctuation() {
        let t = Typesetter()
        let layout = t.layout(text: "既然已经证明你有用，只要别惹人厌，代表就不会对你太狠。", in: CGRect(x: 0, y: 0, width: 160, height: 300), style: style)
        #expect(layout.lines.count > 1)
        #expect(layout.lines.allSatisfy { !"，。！？…".contains($0.first!) })
        #expect(layout.lines.joined() == "既然已经证明你有用，只要别惹人厌，代表就不会对你太狠。")
        #expect(layout.lines.allSatisfy { t.width(of: $0, size: layout.fontSize, style: style) <= 160 }, "push-out, no overhang")
    }

    @Test func punctuationPushesThePreviousCharacterDown() {
        let t = Typesetter()
        let lines = t.wrap("我们走吧，死掉也……", size: 50, width: 410, style: style)
        #expect(lines.allSatisfy { !"，。！？…".contains($0.first!) }, "no line starts with punctuation")
        #expect(lines.allSatisfy { t.width(of: $0, size: 50, style: style) <= 410 })
    }

    @Test func prefersBreakingAfterAPause() {
        let t = Typesetter()
        #expect(t.wrap("就这样，死掉也……", size: 80, width: 410, style: style) == ["就这样，", "死掉也……"])
    }

    @Test func biggerAreaGivesBiggerFont() {
        let t = Typesetter()
        let small = t.layout(text: "听好了，金美度。", in: CGRect(x: 0, y: 0, width: 120, height: 60), style: style)
        let large = t.layout(text: "听好了，金美度。", in: CGRect(x: 0, y: 0, width: 360, height: 180), style: style)
        #expect(large.fontSize > small.fontSize)
    }

    @Test func bubbleAreaIsInsideTheBubbleAndCoversTheTextBox() {
        let region = ReviewRegion(
            id: "a", kind: .bubble, origin: .auto, bubbleBox: Box(x0: 100, y0: 100, x1: 500, y1: 400),
            textBox: Box(x0: 150, y0: 200, x1: 450, y1: 260), score: 1, review: .confirmed, edited: false
        )
        let area = Typesetter.textArea(for: region)
        #expect(CGRect(x: 100, y: 100, width: 400, height: 300).contains(area))
        #expect(area.contains(CGRect(x: 150, y: 200, width: 300, height: 60)))
    }

    /// Writes a rendered slice of a real chapter for eyeballing: COMIC_RENDER_CHAPTER=<raw dir> COMIC_RENDER_OUT=<png>.
    @Test(.enabled(if: ProcessInfo.processInfo.environment["COMIC_RENDER_CHAPTER"] != nil))
    func renderRealSlice() throws {
        let env = ProcessInfo.processInfo.environment
        let chapter = URL(filePath: env["COMIC_RENDER_CHAPTER"]!)
        let index = Int(env["COMIC_RENDER_SLICE"] ?? "0") ?? 0
        let data = try Data(contentsOf: chapter.appending(path: ".comic_translate/regions.json"))
        let doc = try JSONDecoder().decode(ChapterRegions.self, from: data)
        let files = try FileManager.default.contentsOfDirectory(atPath: chapter.path(percentEncoded: false))
            .filter { $0.hasSuffix(".jpg") || $0.hasSuffix(".png") || $0.hasSuffix(".webp") }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
        var offset = 0
        var slices: [StripSlice] = []
        for (i, f) in files.enumerated() {
            let img = try #require(CGImage.load(chapter.appending(path: f)))
            slices.append(StripSlice(index: i, file: f, width: img.width, height: img.height, scale: 1, offsetY: offset, stripHeight: img.height))
            offset += img.height
        }
        let layout = StripLayout(root: chapter.path, width: slices[0].width, height: offset, slices: slices, skipped: [])
        let slice = slices[index]
        let stem = (slice.file as NSString).deletingPathExtension
        let clean = try #require(CGImage.load(chapter.appending(path: ".comic_translate/clean/\(stem).png")))
        let original = CGImage.load(chapter.appending(path: slice.file))
        let fonts = env["COMIC_RENDER_FONTS"].map { f -> Typesetter.Fonts in
            let parts = f.split(separator: ",").map(String.init)
            return Typesetter.Fonts(
                dialogue: parts[0], sfx: parts.count > 1 ? parts[1] : parts[0], sfxSoft: parts.count > 2 ? parts[2] : nil)
        } ?? .standard
        let out = try #require(SliceRenderer(fonts: fonts).render(slice: slice, layout: layout, regions: doc.regions, clean: clean, original: original))
        #expect(out.write(to: URL(filePath: env["COMIC_RENDER_OUT"]!)))
    }

    /// One region of a real chapter, lettered across the slices it spans, cropped next to the
    /// original: COMIC_RENDER_CHAPTER=<dir> COMIC_RENDER_REGION=<id> COMIC_RENDER_OUT=<png>
    /// (COMIC_RENDER_AUTO=1 drops the manual adjustments).
    @Test(.enabled(if: ProcessInfo.processInfo.environment["COMIC_RENDER_REGION"] != nil))
    func renderRealRegion() throws {
        let env = ProcessInfo.processInfo.environment
        let chapter = URL(filePath: env["COMIC_RENDER_CHAPTER"]!)
        var doc = try JSONDecoder().decode(
            ChapterRegions.self, from: Data(contentsOf: chapter.appending(path: ".comic_translate/regions.json")))
        if env["COMIC_RENDER_AUTO"] != nil { for i in doc.regions.indices { doc.regions[i].typeset = nil } }
        if let direction = env["COMIC_RENDER_DIRECTION"], let i = doc.regions.firstIndex(where: { $0.id == env["COMIC_RENDER_REGION"] }) {
            doc.regions[i].sfxDirection = direction
        }
        // Downloaded art fonts (the app keeps them in its font folder): COMIC_RENDER_FONT_DIR=<dir>.
        let fontDir = env["COMIC_RENDER_FONT_DIR"].map { URL(filePath: $0) }
        let ttf = fontDir.flatMap { try? FileManager.default.contentsOfDirectory(at: $0, includingPropertiesForKeys: nil) } ?? []
        CTFontManagerRegisterFontURLs(ttf.filter { $0.pathExtension == "ttf" } as CFArray, .process, true, nil)
        let region = try #require(doc.regions.first { $0.id == env["COMIC_RENDER_REGION"] })
        let files = try FileManager.default.contentsOfDirectory(atPath: chapter.path(percentEncoded: false))
            .filter { $0.hasSuffix(".jpg") || $0.hasSuffix(".png") || $0.hasSuffix(".webp") }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
        var offset = 0
        var slices: [StripSlice] = []
        for (i, f) in files.enumerated() {
            let img = try #require(CGImage.load(chapter.appending(path: f)))
            slices.append(StripSlice(index: i, file: f, width: img.width, height: img.height, scale: 1, offsetY: offset, stripHeight: img.height))
            offset += img.height
        }
        let layout = StripLayout(root: chapter.path, width: slices[0].width, height: offset, slices: slices, skipped: [])
        func images(_ s: StripSlice) -> (clean: CGImage, original: CGImage?)? {
            let stem = (s.file as NSString).deletingPathExtension
            guard let clean = CGImage.load(chapter.appending(path: ".comic_translate/clean/\(stem).png")) else { return nil }
            return (clean, CGImage.load(chapter.appending(path: s.file)))
        }
        let box = region.outerBox.rect.insetBy(dx: -60, dy: -60)
        let parts = slices.filter { CGFloat($0.offsetY + $0.stripHeight) > box.minY && CGFloat($0.offsetY) < box.maxY }
        let w = layout.width, h = Int(box.height)
        let ctx = try #require(CGContext(
            data: nil, width: w * 2, height: h, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        for part in parts {
            let pair = try #require(images(part))
            let fonts = env["COMIC_RENDER_FONTS"].map { f -> Typesetter.Fonts in
                let parts = f.split(separator: ",").map(String.init)
                return Typesetter.Fonts(dialogue: parts[0], sfx: parts[1], sfxSoft: parts[2])
            } ?? .standard
            let drawn = try #require(SliceRenderer(fonts: fonts).render(
                slice: part, layout: layout, regions: doc.regions, clean: pair.clean, original: pair.original,
                neighbors: images))
            let y = CGFloat(h) - (CGFloat(part.offsetY + part.stripHeight) - box.minY)
            ctx.draw(try #require(pair.original), in: CGRect(x: 0, y: y, width: CGFloat(w), height: CGFloat(part.stripHeight)))
            ctx.draw(drawn, in: CGRect(x: CGFloat(w), y: y, width: CGFloat(w), height: CGFloat(part.stripHeight)))
        }
        #expect(try #require(ctx.makeImage()).write(to: URL(filePath: env["COMIC_RENDER_OUT"]!)))
    }

    /// Every region's automatic lettering of a real chapter as JSON, the reference the engine's
    /// typesetter is compared with (M5 P2): COMIC_LAYOUT_DUMP=<chapter dir> COMIC_LAYOUT_OUT=<json>.
    /// Manual adjustments are kept unless COMIC_LAYOUT_AUTO=1.
    @Test(.enabled(if: ProcessInfo.processInfo.environment["COMIC_LAYOUT_DUMP"] != nil))
    func dumpChapterLayouts() throws {
        let env = ProcessInfo.processInfo.environment
        let chapter = URL(filePath: env["COMIC_LAYOUT_DUMP"]!)
        var doc = try JSONDecoder().decode(
            ChapterRegions.self, from: Data(contentsOf: chapter.appending(path: ".comic_translate/regions.json")))
        if env["COMIC_LAYOUT_AUTO"] != nil { for i in doc.regions.indices { doc.regions[i].typeset = nil } }
        let files = try FileManager.default.contentsOfDirectory(atPath: chapter.path(percentEncoded: false))
            .filter { $0.hasSuffix(".jpg") || $0.hasSuffix(".png") || $0.hasSuffix(".webp") }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
        var offset = 0
        var slices: [StripSlice] = []
        for (i, f) in files.enumerated() {
            let img = try #require(CGImage.load(chapter.appending(path: f)))
            slices.append(StripSlice(index: i, file: f, width: img.width, height: img.height, scale: 1, offsetY: offset, stripHeight: img.height))
            offset += img.height
        }
        let layout = StripLayout(root: chapter.path, width: slices[0].width, height: offset, slices: slices, skipped: [])
        let renderer = SliceRenderer()
        func images(_ s: StripSlice) -> (clean: CGImage, original: CGImage?)? {
            let stem = (s.file as NSString).deletingPathExtension
            guard let c = CGImage.load(chapter.appending(path: ".comic_translate/clean/\(stem).png")) else { return nil }
            return (c, CGImage.load(chapter.appending(path: s.file)))
        }
        func hex(_ c: CGColor) -> String { TypesetStyle.hex(c) }
        var out: [[String: Any]] = []
        var seen = Set<String>()
        for s in slices {
            guard let (clean, original) = images(s) else { continue }
            let top = CGFloat(s.offsetY), bottom = top + CGFloat(s.stripHeight)
            for region in doc.regions where !seen.contains(region.id) {
                guard let text = region.displayText?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { continue }
                let (area, _) = Typesetter.textFrame(for: region)
                guard area.maxY > top, area.minY < bottom else { continue }
                guard let l = renderer.lettering(
                    for: region, text: text, slice: s, layout: layout, clean: clean, original: original, neighbors: images
                ) else { continue }
                seen.insert(region.id)
                var setter = renderer.typesetter
                setter.verbatim = region.translationEdited
                out.append([
                    "id": region.id, "slice": s.file, "text": text, "kind": region.kind.rawValue,
                    "fontName": l.style.fontName, "fontSize": l.fontSize, "lines": l.lines, "lineHeight": l.lineHeight,
                    "area": [l.area.minX, l.area.minY, l.area.width, l.area.height],
                    "rotation": l.rotation, "stagger": l.stagger, "lineCenters": l.lineCenters ?? [],
                    "fill": hex(l.style.fill), "alpha": l.style.fill.alpha, "stroke": l.style.stroke.map(hex) ?? "",
                    "strokeRatio": l.style.strokeRatio, "jitter": l.style.jitter,
                    "segments": Typesetter.segments(Typesetter.normalize(text).replacingOccurrences(of: "\n", with: "")),
                    "lineWidths": l.lines.map { setter.width(of: $0, size: l.fontSize, style: l.style) },
                ])
            }
        }
        let data = try JSONSerialization.data(withJSONObject: ["width": layout.width, "regions": out], options: [.prettyPrinted, .sortedKeys])
        try data.write(to: URL(filePath: env["COMIC_LAYOUT_OUT"] ?? "/tmp/layouts.json"))
        print("dumped \(out.count) regions")
    }

    /// Lists the regions of a real chapter lettered with mostly one character per line:
    /// COMIC_SCAN_CHAPTER=<dir>.
    @Test(.enabled(if: ProcessInfo.processInfo.environment["COMIC_SCAN_CHAPTER"] != nil))
    func scanStubLines() throws {
        let chapter = URL(filePath: ProcessInfo.processInfo.environment["COMIC_SCAN_CHAPTER"]!)
        let doc = try JSONDecoder().decode(
            ChapterRegions.self, from: Data(contentsOf: chapter.appending(path: ".comic_translate/regions.json")))
        let files = try FileManager.default.contentsOfDirectory(atPath: chapter.path(percentEncoded: false))
            .filter { $0.hasSuffix(".jpg") || $0.hasSuffix(".png") || $0.hasSuffix(".webp") }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
        var offset = 0
        var slices: [StripSlice] = []
        for (i, f) in files.enumerated() {
            let img = try #require(CGImage.load(chapter.appending(path: f)))
            slices.append(StripSlice(index: i, file: f, width: img.width, height: img.height, scale: 1, offsetY: offset, stripHeight: img.height))
            offset += img.height
        }
        let layout = StripLayout(root: chapter.path, width: slices[0].width, height: offset, slices: slices, skipped: [])
        let numbers = Dictionary(uniqueKeysWithValues: doc.regions.enumerated().map { ($1.id, $0 + 1) })
        for s in slices {
            let stem = (s.file as NSString).deletingPathExtension
            guard let clean = CGImage.load(chapter.appending(path: ".comic_translate/clean/\(stem).png")) else { continue }
            _ = SliceRenderer().render(
                slice: s, layout: layout, regions: doc.regions, clean: clean, original: CGImage.load(chapter.appending(path: s.file)),
                lettering: { id, l in
                    let show = (ProcessInfo.processInfo.environment["COMIC_SCAN_SHOW"] ?? "").split(separator: ",").compactMap { Int($0) }
                    if show.contains(numbers[id] ?? 0) { print("SHOW #\(numbers[id] ?? 0) size=\(Int(l.fontSize)) \(l.lines)") }
                    let short = l.lines.filter { $0.filter { !$0.isWhitespace && !"…！？!?。，".contains($0) }.count <= 1 }.count
                    guard l.lines.count >= 2, short * 2 >= l.lines.count else { return }
                    let r = doc.regions.first { $0.id == id }!
                    print("STUB #\(numbers[id] ?? 0) \(r.kind) manual=\(r.typeset != nil) size=\(Int(l.fontSize)) area=\(Int(l.area.width))x\(Int(l.area.height)) \(l.lines)")
                })
        }
    }

    /// Times re-rendering the band around one region while only its offset changes (a drag):
    /// COMIC_PERF_CHAPTER=<dir> COMIC_PERF_REGION=<id>.
    @Test(.enabled(if: ProcessInfo.processInfo.environment["COMIC_PERF_REGION"] != nil))
    func dragRenderTiming() throws {
        let env = ProcessInfo.processInfo.environment
        let chapter = URL(filePath: env["COMIC_PERF_CHAPTER"]!)
        var doc = try JSONDecoder().decode(
            ChapterRegions.self, from: Data(contentsOf: chapter.appending(path: ".comic_translate/regions.json")))
        let files = try FileManager.default.contentsOfDirectory(atPath: chapter.path(percentEncoded: false))
            .filter { $0.hasSuffix(".jpg") || $0.hasSuffix(".png") || $0.hasSuffix(".webp") }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
        var offset = 0
        var slices: [StripSlice] = []
        for (i, f) in files.enumerated() {
            let img = try #require(CGImage.load(chapter.appending(path: f)))
            slices.append(StripSlice(index: i, file: f, width: img.width, height: img.height, scale: 1, offsetY: offset, stripHeight: img.height))
            offset += img.height
        }
        let layout = StripLayout(root: chapter.path, width: slices[0].width, height: offset, slices: slices, skipped: [])
        let index = try #require(doc.regions.firstIndex { $0.id == env["COMIC_PERF_REGION"] })
        let box = doc.regions[index].outerBox.rect
        let slice = try #require(slices.first { CGFloat($0.offsetY + $0.stripHeight) > box.minY })
        let stem = (slice.file as NSString).deletingPathExtension
        let clean = try #require(CGImage.load(chapter.appending(path: ".comic_translate/clean/\(stem).png")))
        let original = CGImage.load(chapter.appending(path: slice.file))
        let renderer = SliceRenderer()
        let y0 = max(0, Int(box.minY) - slice.offsetY - 300), y1 = min(slice.height, Int(box.maxY) - slice.offsetY + 300)
        var times: [Int] = []
        for step in 0..<8 {
            var style = doc.regions[index].typeset ?? TypesetStyle()
            if env["COMIC_PERF_SCALE"] != nil { style.size = Double(40 + step * 2) } else { style.offsetX = Double(step * 3) }
            doc.regions[index].typeset = style
            let t = Date()
            _ = renderer.render(
                slice: slice, layout: layout, regions: doc.regions, clean: clean, original: original, rows: y0..<y1,
                neighbors: { part in
                    let stem = (part.file as NSString).deletingPathExtension
                    guard let c = CGImage.load(chapter.appending(path: ".comic_translate/clean/\(stem).png")) else { return nil }
                    return (c, CGImage.load(chapter.appending(path: part.file)))
                })
            times.append(Int(Date().timeIntervalSince(t) * 1000))
        }
        print("PERF ms per drag frame", times)
    }

    @Test func exportedPagesCarryTheProductMarkBelowTheArt() throws {
        let ctx = try #require(CGContext(
            data: nil, width: 400, height: 300, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        ctx.setFillColor(CGColor(srgbRed: 0.2, green: 0.4, blue: 0.8, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: 400, height: 300))
        let page = try #require(ctx.makeImage())
        let marked = try #require(Watermark.standard.apply(to: page))
        let band = Watermark.standard.bandHeight(forWidth: 400)
        #expect(marked.width == 400 && marked.height == 300 + band)
        // The art is untouched; the band below it holds dark text pixels on white.
        var px = [UInt8](repeating: 0, count: 400 * marked.height * 4)
        let read = try #require(CGContext(
            data: &px, width: 400, height: marked.height, bitsPerComponent: 8, bytesPerRow: 400 * 4,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        read.draw(marked, in: CGRect(x: 0, y: 0, width: 400, height: marked.height))
        func at(_ x: Int, _ yFromTop: Int) -> [UInt8] { let i = (yFromTop * 400 + x) * 4; return Array(px[i..<i + 3]) }
        #expect(at(200, 150) == at(10, 10), "the page is unchanged")
        let bandRows = (300 + 2)..<(300 + band)
        let dark = bandRows.reduce(0) { n, y in n + (0..<400).filter { at($0, y)[0] < 200 }.count }
        #expect(dark > 50, "the mark's text is drawn in the band")
    }

    /// Writes a page with the product mark for a look: COMIC_WM_IN=<image> COMIC_WM_OUT=<png>.
    @Test(.enabled(if: ProcessInfo.processInfo.environment["COMIC_WM_IN"] != nil))
    func watermarkSample() throws {
        let env = ProcessInfo.processInfo.environment
        let page = try #require(CGImage.load(URL(filePath: env["COMIC_WM_IN"]!)))
        #expect(try #require(Watermark.standard.apply(to: page)).write(to: URL(filePath: env["COMIC_WM_OUT"]!)))
    }

    @Test func breaksBetweenWordsNotInsideThem() {
        let units = Typesetter.segments("唔现在已经够了吧……!!")
        #expect(units.contains { $0.contains("已经") })
        #expect(units.allSatisfy { !Typesetter.noLineStart.contains($0.first!) })  // punctuation glued
    }

    @Test func shortBubbleTextStaysOnOneLine() {
        let t = Typesetter()
        let layout = t.layout(text: "不够。", in: CGRect(x: 0, y: 0, width: 265, height: 232), shape: .ellipse, style: style, ceiling: 54)
        #expect(layout.lines == ["不够。"])
    }

    @Test func measuresTiltAndColourOfErasedSfx() throws {
        func canvas(_ draw: (CGContext) -> Void) throws -> CGImage {
            let ctx = try #require(CGContext(
                data: nil, width: 400, height: 300, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
            ctx.setFillColor(CGColor(gray: 1, alpha: 1))
            ctx.fill(CGRect(x: 0, y: 0, width: 400, height: 300))
            draw(ctx)
            return try #require(ctx.makeImage())
        }
        let red = CGColor(srgbRed: 0.7, green: 0.1, blue: 0.12, alpha: 1)
        let original = try canvas { ctx in  // a red bar tilted 20° (counter-clockwise in CG's y-up space)
            ctx.translateBy(x: 200, y: 150)
            ctx.rotate(by: .pi / 9)
            ctx.setFillColor(red)
            ctx.fill(CGRect(x: -120, y: -25, width: 240, height: 50))
        }
        let clean = try canvas { _ in }
        let slice = StripSlice(index: 0, file: "a.png", width: 400, height: 300, scale: 1, offsetY: 0, stripHeight: 300)
        let ink = try #require(SliceRenderer.inkShape(
            original: original, clean: clean, stripRect: CGRect(x: 0, y: 0, width: 400, height: 300), slice: slice))
        #expect(abs(abs(ink.angle) - .pi / 9) < 0.06)
        #expect(ink.angle < 0)  // y-down strip space: rising to the right is a negative angle
        #expect(ink.saturated)
        #expect(abs(ink.length - 240) < 30)
        #expect(abs(ink.center.x - 200) < 8 && abs(ink.center.y - 150) < 8)
    }

    @Test func measuresTranslucentLetteringAndDrawsItSeeThrough() throws {
        // A light grey face at 60% over a dark-to-light gradient, with an opaque dark outline
        // (作品W2 1화 쾅탕탕탕): the measured face is translucent, the outline is kept.
        let w = 400, h = 300
        func canvas(_ draw: (CGContext) -> Void) throws -> CGImage {
            let ctx = try #require(CGContext(
                data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
            for x in 0..<w {  // the picture: dark on the left, light on the right
                ctx.setFillColor(CGColor(gray: 0.05 + 0.9 * CGFloat(x) / CGFloat(w), alpha: 1))
                ctx.fill(CGRect(x: x, y: 0, width: 1, height: h))
            }
            draw(ctx)
            return try #require(ctx.makeImage())
        }
        let letters = { (ctx: CGContext) in
            for y in stride(from: 40, to: 260, by: 70) {
                let bar = CGRect(x: 30, y: y, width: 340, height: 34)
                ctx.setStrokeColor(CGColor(gray: 0.22, alpha: 1))
                ctx.setLineWidth(8)
                ctx.stroke(bar)
                ctx.setFillColor(CGColor(gray: 0.85, alpha: 0.6))
                ctx.fill(bar.insetBy(dx: 4, dy: 4))
            }
        }
        let original = try canvas(letters)
        let clean = try canvas { _ in }
        let see = try #require(SliceRenderer.translucency(original: original, clean: clean))
        #expect(abs(see.alpha - 0.6) < 0.12)
        #expect(see.outline != nil)
        #expect(abs((see.face.components?[0] ?? 0) - 0.85) < 0.1)

        // Solid ink is not translucent.
        let solid = try canvas { ctx in
            ctx.setFillColor(CGColor(gray: 0.1, alpha: 1))
            ctx.fill(CGRect(x: 30, y: 40, width: 340, height: 200))
        }
        #expect(SliceRenderer.translucency(original: solid, clean: clean) == nil)
    }

    @Test func handDrawnLetteringIsStableAndDiffersFromThePlainFont() throws {
        func draw(jitter: CGFloat) throws -> [UInt8] {
            var data = [UInt8](repeating: 0, count: 600 * 200 * 4)
            let ctx = try #require(CGContext(
                data: &data, width: 600, height: 200, bitsPerComponent: 8, bytesPerRow: 600 * 4,
                space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
            ctx.translateBy(x: 0, y: 200)
            ctx.scaleBy(x: 1, y: -1)
            let t = Typesetter()
            let style = Typesetter.Style(fontName: "HanziPenSC-W5", fill: CGColor(gray: 0.8, alpha: 0.6),
                                         stroke: CGColor(gray: 0.2, alpha: 1), strokeRatio: 0.06, jitter: jitter)
            let layout = Typesetter.Layout(area: CGRect(x: 0, y: 0, width: 600, height: 200), fontSize: 120,
                                           lines: ["呜呜呜呜"], style: style, lineHeight: 140)
            t.draw(layout, in: ctx)
            return data
        }
        let a = try draw(jitter: 0.6), b = try draw(jitter: 0.6), plain = try draw(jitter: 0)
        #expect(a == b)  // the same on every render (preview = export)
        #expect(a != plain)
    }

    @Test func stubLinesAreAvoided() {
        let t = Typesetter()
        #expect(t.paragraphs(of: "我\n吃点东西……") == ["我吃点东西……"])  // a lone 我 joins its line
        #expect(t.paragraphs(of: "我……\n醉得那么厉害吗？") == ["我……", "醉得那么厉害吗？"])  // a pause: kept
        #expect(t.paragraphs(of: "打击1.\n打击2.") == ["打击1.", "打击2."])
        var verbatim = Typesetter()
        verbatim.verbatim = true
        #expect(verbatim.paragraphs(of: "我\n吃点东西") == ["我", "吃点东西"])  // a person's breaks stay
        let lines = t.destub(["全都是因为", "我……"], size: 40, style: style) { _ in 1000 }
        #expect(lines == ["全都是", "因为我……"])
    }

    @Test func aWrapWidthSetByHandRewrapsAtTheSameSize() throws {
        let w = 600, h = 600
        let ctx = try #require(CGContext(
            data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
        let clean = try #require(ctx.makeImage())
        let slice = StripSlice(index: 0, file: "a.png", width: w, height: h, scale: 1, offsetY: 0, stripHeight: h)
        let layout = StripLayout(root: "/", width: w, height: h, slices: [slice], skipped: [])
        var region = ReviewRegion(
            id: "t", kind: .text, origin: .manual, bubbleBox: nil, textBox: Box(x0: 100, y0: 100, x1: 500, y1: 300),
            score: nil, review: .confirmed, edited: false, translation: "美度啊，肉钱我给你放进去了。")
        region.typeset = TypesetStyle(size: 40)
        var drawn: [SliceRenderer.Lettering] = []
        _ = SliceRenderer().render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil) { drawn.append($1) }
        region.typeset = TypesetStyle(size: 40, width: 130)
        _ = SliceRenderer().render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil) { drawn.append($1) }
        #expect(drawn.count == 2)
        #expect(drawn[1].fontSize == 40)
        #expect(drawn[1].lines.count > drawn[0].lines.count)
        #expect(drawn[1].blockSize.width <= 140)
    }

    @Test func bandRenderMatchesTheFullSliceAndManualStyleApplies() throws {
        // A white slice with one bubble; render all of it and just a band, compare pixels.
        let w = 400, h = 900
        let ctx = try #require(CGContext(
            data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
        let clean = try #require(ctx.makeImage())
        let slice = StripSlice(index: 0, file: "a.png", width: w, height: h, scale: 1, offsetY: 0, stripHeight: h)
        let layout = StripLayout(root: "/", width: w, height: h, slices: [slice], skipped: [])
        var region = ReviewRegion(
            id: "b", kind: .bubble, origin: .manual, bubbleBox: Box(x0: 50, y0: 300, x1: 350, y1: 600), textBox: nil,
            score: nil, review: .confirmed, edited: false, translation: "美度啊，肉钱我给你放进去了。")
        let renderer = SliceRenderer()
        var auto: SliceRenderer.Lettering?
        let full = try #require(renderer.render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil) { auto = $1 })
        let band = try #require(renderer.render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil, rows: 350..<550))
        #expect(band.height == 200)
        let fromFull = try #require(full.cropping(to: CGRect(x: 0, y: 350, width: w, height: 200)))
        #expect(pixels(band) == pixels(fromFull), "a band is exactly the same pixels as the full render")

        region.typeset = TypesetStyle(size: 30, color: "#C00000", rotation: -10)
        var manual: SliceRenderer.Lettering?
        _ = renderer.render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil) { manual = $1 }
        #expect(auto?.fontSize != 30 && manual?.fontSize == 30)
        #expect(manual?.fill == "#C00000" && abs((manual?.rotationDegrees ?? 0) + 10) < 0.01)
    }

    @Test func fixedLinesStayWhateverTheSizeOrBox() throws {
        // Lines fixed by hand are drawn as they are at the hand-set size, even in a narrow box,
        // and the lettering reports its block for the 译图 handles.
        let w = 400, h = 900
        let ctx = try #require(CGContext(
            data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
        let clean = try #require(ctx.makeImage())
        let slice = StripSlice(index: 0, file: "a.png", width: w, height: h, scale: 1, offsetY: 0, stripHeight: h)
        let layout = StripLayout(root: "/", width: w, height: h, slices: [slice], skipped: [])
        var region = ReviewRegion(
            id: "t", kind: .text, origin: .manual, bubbleBox: nil, textBox: Box(x0: 150, y0: 300, x1: 230, y1: 600),
            score: nil, review: .confirmed, edited: false, translation: "美度啊，肉钱我给你放进去了。")
        let renderer = SliceRenderer()
        var drawn: SliceRenderer.Lettering?
        region.typeset = TypesetStyle(size: 36, lines: ["美度啊，", "肉钱我给你放进去了。"])
        _ = renderer.render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil) { drawn = $1 }
        #expect(drawn?.lines == ["美度啊，", "肉钱我给你放进去了。"] && drawn?.fontSize == 36)
        #expect((drawn?.blockSize.width ?? 0) > 36 * 9, "the long line is drawn whole, wider than the box")
        #expect(abs((drawn?.blockSize.height ?? 0) - 2 * (drawn?.lineSpacing ?? 0) * 36) < 0.5)

        // The text changed: the fixed lines no longer spell it, so it is laid out afresh.
        region.translation = "别的话"
        _ = renderer.render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil) { drawn = $1 }
        #expect(drawn?.lines.joined() == "别的话")
        #expect(TypesetStyle(lines: ["a b", "c"]).fixedLines(for: "ab\nc") == ["a b", "c"])
    }

    @Test func sfxAcrossASeamIsLetteredTheSameInBothSlices() throws {
        // A red bar tilted -20° drawn across the seam of two 300 px slices (strip y 300).
        func canvas(_ offset: CGFloat, bar: Bool) throws -> CGImage {
            let ctx = try #require(CGContext(
                data: nil, width: 400, height: 300, bitsPerComponent: 8, bytesPerRow: 0,
                space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
            ctx.setFillColor(CGColor(gray: 1, alpha: 1))
            ctx.fill(CGRect(x: 0, y: 0, width: 400, height: 300))
            if bar {  // strip coordinates (y down) -> this slice's CG space (y up)
                ctx.translateBy(x: 0, y: 300 - offset)
                ctx.scaleBy(x: 1, y: -1)
                ctx.translateBy(x: 200, y: 300)
                ctx.rotate(by: -.pi / 9)
                ctx.setFillColor(CGColor(srgbRed: 0.7, green: 0.1, blue: 0.12, alpha: 1))
                ctx.fill(CGRect(x: -120, y: -25, width: 240, height: 50))
            }
            return try #require(ctx.makeImage())
        }
        let a = StripSlice(index: 0, file: "1.png", width: 400, height: 300, scale: 1, offsetY: 0, stripHeight: 300)
        let b = StripSlice(index: 1, file: "2.png", width: 400, height: 300, scale: 1, offsetY: 300, stripHeight: 300)
        let layout = StripLayout(root: "/", width: 400, height: 600, slices: [a, b], skipped: [])
        let images = [
            "1.png": (clean: try canvas(0, bar: false), original: try canvas(0, bar: true)),
            "2.png": (clean: try canvas(-300, bar: false), original: try canvas(-300, bar: true)),
        ]
        let region = ReviewRegion(
            id: "s", kind: .sfx, origin: .manual, bubbleBox: nil, textBox: Box(x0: 60, y0: 230, x1: 340, y1: 370),
            score: nil, review: .confirmed, edited: false, translation: "磨蹭")
        let renderer = SliceRenderer()
        var seen: [SliceRenderer.Lettering] = []
        for slice in [a, b] {
            let own = try #require(images[slice.file])
            _ = renderer.render(
                slice: slice, layout: layout, regions: [region], clean: own.clean, original: own.original,
                lettering: { _, l in seen.append(l) }, neighbors: { part in images[part.file].map { ($0.clean, $0.original) } })
        }
        #expect(seen.count == 2 && seen[0] == seen[1], "identical lettering on both sides of the seam")
        #expect(abs(abs(seen[0].rotationDegrees) - 20) < 4, "follows the original tilt across the seam")
        #expect(seen[0].fill != "#141414", "takes the red of the original")
    }

        @Test func workDefaultsApplyUnlessTheRegionHasItsOwn() throws {
        let ctx = try #require(CGContext(
            data: nil, width: 400, height: 600, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: 400, height: 600))
        let clean = try #require(ctx.makeImage())
        let slice = StripSlice(index: 0, file: "a.png", width: 400, height: 600, scale: 1, offsetY: 0, stripHeight: 600)
        let layout = StripLayout(root: "/", width: 400, height: 600, slices: [slice], skipped: [])
        var region = ReviewRegion(
            id: "b", kind: .bubble, origin: .manual, bubbleBox: Box(x0: 50, y0: 150, x1: 350, y1: 450), textBox: nil,
            score: nil, review: .confirmed, edited: false, translation: "美度啊")
        var defaults = TypesetDefaults()
        defaults.dialogue = CategoryDefaults(strokeColor: "#FF0000", strokeWidth: 0.12, lineSpacing: 1.5)
        var seen: SliceRenderer.Lettering?
        _ = SliceRenderer(defaults: defaults).render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil) { seen = $1 }
        #expect(seen?.stroke == "#FF0000" && abs((seen?.strokeRatio ?? 0) - 0.12) < 0.001)
        #expect(abs((seen?.lineSpacing ?? 0) - 1.5) < 0.01)
        region.typeset = TypesetStyle(strokeColor: "none")
        _ = SliceRenderer(defaults: defaults).render(slice: slice, layout: layout, regions: [region], clean: clean, original: nil) { seen = $1 }
        #expect(seen?.stroke == nil, "the region's own setting wins over the work's default")
    }

        private func pixels(_ image: CGImage) -> [UInt8] {
        var data = [UInt8](repeating: 0, count: image.width * image.height * 4)
        let ctx = CGContext(
            data: &data, width: image.width, height: image.height, bitsPerComponent: 8, bytesPerRow: image.width * 4,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        return data
    }

    @Test func compactsRunsOfExclamationMarks() {
        #expect(Typesetter.normalize("够了吧……！！") == "够了吧……!!")
        #expect(Typesetter.normalize("什么？！真的...") == "什么?!真的……")
        #expect(Typesetter.normalize("好！") == "好！")
    }

    @Test func ellipseKeepsLinesInsideTheBubble() {
        let t = Typesetter()
        let area = CGRect(x: 0, y: 0, width: 400, height: 240)
        let layout = t.layout(text: "美度啊，肉钱我给你放进去了。好好补补身子吧。", in: area, shape: .ellipse, style: style, ceiling: 60)
        #expect(layout.lines.count >= 2)
        for (i, line) in layout.lines.enumerated() {
            let limit = t.lineLimit(i, of: layout.lines.count, size: layout.fontSize, area: area, shape: .ellipse)
            #expect(t.width(of: line, size: layout.fontSize, style: style) <= limit)
            #expect(limit < area.width)  // narrower than the bounding box
        }
    }

    /// Whole-chapter export + CBZ when COMIC_EXPORT_OUT is also set.
    @Test(.enabled(if: ProcessInfo.processInfo.environment["COMIC_EXPORT_OUT"] != nil))
    func exportRealChapter() throws {
        let env = ProcessInfo.processInfo.environment
        let chapter = URL(filePath: env["COMIC_RENDER_CHAPTER"]!)
        let doc = try JSONDecoder().decode(
            ChapterRegions.self, from: Data(contentsOf: chapter.appending(path: ".comic_translate/regions.json")))
        let files = try FileManager.default.contentsOfDirectory(atPath: chapter.path(percentEncoded: false))
            .filter { $0.hasSuffix(".jpg") || $0.hasSuffix(".png") }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
        var offset = 0
        var slices: [StripSlice] = []
        for (i, f) in files.enumerated() {
            let img = try #require(CGImage.load(chapter.appending(path: f)))
            slices.append(StripSlice(index: i, file: f, width: img.width, height: img.height, scale: 1, offsetY: offset, stripHeight: img.height))
            offset += img.height
        }
        let layout = StripLayout(root: chapter.path, width: slices[0].width, height: offset, slices: slices, skipped: [])
        let out = URL(filePath: env["COMIC_EXPORT_OUT"]!, directoryHint: .isDirectory)
        let written = try ChapterExporter().export(
            layout: layout, regions: doc.regions, cleanFolder: doc.clean?.folder ?? ".comic_translate/clean", to: out)
        #expect(written.count == slices.count)
        let cbz = out.deletingLastPathComponent().appending(path: out.lastPathComponent + ".cbz")
        try ChapterExporter.makeCBZ(from: out, to: cbz)
        #expect(FileManager.default.fileExists(atPath: cbz.path(percentEncoded: false)))
    }
}
