import CoreGraphics
import Foundation
import Testing
@testable import EngineKit

@Suite("Bubble debug")
struct BubbleDebugTests {
    @Test(.enabled(if: ProcessInfo.processInfo.environment["COMIC_DEBUG_REGION"] != nil))
    func explainOneBubble() throws {
        let env = ProcessInfo.processInfo.environment
        let chapter = URL(filePath: env["COMIC_RENDER_CHAPTER"]!)
        let number = Int(env["COMIC_DEBUG_REGION"]!)!
        let doc = try JSONDecoder().decode(ChapterRegions.self, from: Data(contentsOf: chapter.appending(path: ".comic_translate/regions.json")))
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
        let region = doc.regions[number - 1]
        let bubble = try #require(region.bubbleBox?.rect)
        let slice = try #require(slices.first { CGFloat($0.offsetY) <= bubble.minY && bubble.maxY <= CGFloat($0.offsetY + $0.stripHeight) })
        let stem = (slice.file as NSString).deletingPathExtension
        let clean = try #require(CGImage.load(chapter.appending(path: ".comic_translate/clean/\(stem).png")))
        let mask = try #require(BubbleMask.detect(clean: clean, slice: slice, bubble: bubble,
            seed: region.textBox.map { CGPoint(x: $0.rect.midX, y: $0.rect.midY) } ?? CGPoint(x: bubble.midX, y: bubble.midY)))
        let (top, bottom) = mask.verticalExtent
        print("MASK frame", mask.frame, "extent", top, bottom, "cx", mask.centroidX)
        for y in stride(from: top, to: bottom, by: (bottom - top) / 8) {
            print("  row", Int(y), mask.interval(y0: y, y1: y + 10, around: mask.centroidX) as Any)
        }
        var setter = Typesetter()
        setter.verbatim = region.translationEdited
        var style = Typesetter.style(for: region, background: 1, sfxColor: nil)
        if let font = region.typeset?.font { style.fontName = font }
        let started = Date()
        let result = setter.layoutInBubble(text: region.displayText ?? "", mask: mask, style: style, cap: 60)
        print("LAYOUT ms", Int(Date().timeIntervalSince(started) * 1000))
        let t2 = Date()
        _ = BubbleMask.detect(clean: clean, slice: slice, bubble: bubble, seed: CGPoint(x: bubble.midX, y: bubble.midY))
        print("MASK ms", Int(Date().timeIntervalSince(t2) * 1000))
        print("RESULT", result.map { "\($0.fontSize) \($0.lines) area \($0.area) centers \($0.lineCenters ?? [])" } ?? "nil")
    }
}
