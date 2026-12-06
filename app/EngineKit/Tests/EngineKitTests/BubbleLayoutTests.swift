import CoreGraphics
import Testing
@testable import EngineKit

@Suite("Bubble layout")
struct BubbleLayoutTests {
    /// A white ellipse (the bubble) on dark artwork, 600×500 strip pixels.
    private func scene() throws -> (CGImage, StripSlice, CGRect) {
        let ctx = try #require(CGContext(
            data: nil, width: 600, height: 500, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        ctx.setFillColor(CGColor(gray: 0.1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: 600, height: 500))
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fillEllipse(in: CGRect(x: 100, y: 80, width: 400, height: 320))
        let slice = StripSlice(index: 0, file: "a.png", width: 600, height: 500, scale: 1, offsetY: 0, stripHeight: 500)
        return (try #require(ctx.makeImage()), slice, CGRect(x: 100, y: 100, width: 400, height: 320))
    }

    /// The text's breaks are kept in a bubble too (2화 #62, a list in a box): no "打击2." lines.
    @Test func bubbleLayoutKeepsTheTextLineBreaks() throws {
        let (clean, slice, bubble) = try scene()
        let mask = try #require(BubbleMask.detect(clean: clean, slice: slice, bubble: bubble, seed: CGPoint(x: 300, y: 260)))
        let style = Typesetter.Style(fontName: Typesetter.dialogueFont, fill: CGColor(gray: 0, alpha: 1), stroke: nil, strokeRatio: 0)
        let result = try #require(Typesetter().layoutInBubble(text: "原因：\n1. 打击\n2. 创伤", mask: mask, style: style, cap: 60))
        #expect(result.lines == ["原因：", "1. 打击", "2. 创伤"])
    }

    @Test func findsTheBubbleAndKeepsLinesInsideIt() throws {
        let (clean, slice, bubble) = try scene()
        let mask = try #require(BubbleMask.detect(clean: clean, slice: slice, bubble: bubble, seed: CGPoint(x: 300, y: 260)))
        #expect(mask.interval(y0: 250, y1: 270, around: 300).map { $0.1 - $0.0 } ?? 0 > 350, "wide in the middle")
        #expect(mask.interval(y0: 105, y1: 115, around: 300).map { $0.1 - $0.0 } ?? 999 < 250, "narrow near the top")

        let t = Typesetter()
        let style = Typesetter.Style(fontName: "PingFangSC-Regular", fill: CGColor(gray: 0, alpha: 1), stroke: nil, strokeRatio: 0)
        let layout = try #require(t.layoutInBubble(text: "啊……美度小姐……", mask: mask, style: style, cap: 60))
        #expect(layout.lines == ["啊…", "美度小姐…"], "breaks after punctuation, one ellipsis")
        for (i, line) in layout.lines.enumerated() {
            let y0 = layout.area.minY + CGFloat(i) * layout.lineHeight
            let run = try #require(mask.interval(y0: y0, y1: y0 + layout.lineHeight, around: mask.centroidX))
            let w = t.width(of: line, size: layout.fontSize, style: style)
            let centre = layout.lineCenters![i]
            #expect(centre - w / 2 >= run.0 && centre + w / 2 <= run.1, "line \(i) inside the bubble")
        }
    }

    @Test func leakingFillFallsBack() throws {
        let (clean, slice, _) = try scene()
        // A "bubble" box over the dark art: the fill floods the window, not a bubble.
        #expect(BubbleMask.detect(clean: clean, slice: slice, bubble: CGRect(x: 0, y: 0, width: 90, height: 90),
                                  seed: CGPoint(x: 40, y: 40)) == nil)
    }

    @Test func phrasesAndSplits() {
        #expect(Typesetter.phrases("对啊，唔。现在够了吧……！！") == ["对啊，", "唔。", "现在够了吧……！！"])
        #expect(Typesetter.splits(3, into: 2).count == 2)
    }
}
