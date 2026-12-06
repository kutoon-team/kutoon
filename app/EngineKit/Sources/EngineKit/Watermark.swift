import CoreGraphics
import CoreText
import Foundation

/// The product mark appended under every exported page: a band below the image, the art itself
/// untouched (M6, 2026-12-06). Official builds add it until a license removes it; the editor's
/// preview never shows it.
public struct Watermark: Sendable, Equatable {
    public var text: String
    /// Band height as a share of the page width (bounded below, so narrow pages stay legible).
    public var heightRatio: CGFloat = 0.045
    public var minHeight: CGFloat = 28
    public var fontName = "PingFangSC-Semibold"

    public init(text: String) { self.text = text }

    public static let standard = Watermark(text: "咕咚汉化")

    public func bandHeight(forWidth width: Int) -> Int {
        max(Int(minHeight), Int((CGFloat(width) * heightRatio).rounded()))
    }

    /// `image` with the band added below it.
    public func apply(to image: CGImage) -> CGImage? {
        let w = image.width, band = bandHeight(forWidth: w), h = image.height + band
        guard let ctx = CGContext(
            data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        // y up: the band at the bottom, the page above it.
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: w, height: band))
        ctx.draw(image, in: CGRect(x: 0, y: band, width: w, height: image.height))
        ctx.setFillColor(CGColor(gray: 0.85, alpha: 1))
        ctx.fill(CGRect(x: 0, y: band - 1, width: w, height: 1))  // a hairline between page and band

        let size = CGFloat(band) * 0.5
        let font = CTFontCreateWithName(fontName as CFString, size, nil)
        let attrs: [CFString: Any] = [kCTFontAttributeName: font, kCTForegroundColorAttributeName: CGColor(gray: 0.45, alpha: 1)]
        let line = CTLineCreateWithAttributedString(CFAttributedStringCreate(nil, text as CFString, attrs as CFDictionary))
        let bounds = CTLineGetBoundsWithOptions(line, .useGlyphPathBounds)
        ctx.textPosition = CGPoint(x: (CGFloat(w) - bounds.width) / 2 - bounds.minX, y: (CGFloat(band) - bounds.height) / 2 - bounds.minY)
        CTLineDraw(line, ctx)
        return ctx.makeImage()
    }
}
