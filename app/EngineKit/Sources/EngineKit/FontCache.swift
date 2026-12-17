import CoreText
import Foundation

/// Every CTFont the typesetter uses, created once per (name, size) and shared across threads.
///
/// The first use of a font asks the system font service (fontd) for its properties over a
/// synchronous XPC call. A dozen threads doing that at once for cold fonts could all wait forever
/// on the reply (seen in the test suite: every cooperative thread parked in
/// `XTCopyPropertiesForFont`, 2026-12-17). Creating and warming each font under one lock keeps
/// those calls one at a time; afterwards CTFont objects are immutable and safe to share.
public enum FontCache {
    private struct Key: Hashable {
        let name: String
        let size: CGFloat
    }

    private static let lock = NSLock()
    nonisolated(unsafe) private static var fonts: [Key: CTFont] = [:]
    nonisolated(unsafe) private static var warmed: Set<String> = []

    public static func font(_ name: String, size: CGFloat) -> CTFont {
        let key = Key(name: name, size: size)
        lock.lock()
        defer { lock.unlock() }
        if let hit = fonts[key] { return hit }
        let font = CTFontCreateWithName(name as CFString, size, nil)
        if warmed.insert(name).inserted {
            // Shaping a line resolves the font's script properties (and fallbacks) now, serially.
            let sample = CFAttributedStringCreate(nil, "国가あA!…" as CFString, [kCTFontAttributeName: font] as CFDictionary)!
            _ = CTLineGetTypographicBounds(CTLineCreateWithAttributedString(sample), nil, nil, nil)
        }
        // A missing font comes back as a fallback: not kept, so a font downloaded or imported
        // later is picked up at once.
        guard CTFontCopyPostScriptName(font) as String == name else {
            warmed.remove(name)
            return font
        }
        if fonts.count > 2000 { fonts.removeAll() }
        fonts[key] = font
        return font
    }

    /// Whether a font with exactly this PostScript name is installed (not a fallback).
    public static func isInstalled(_ name: String) -> Bool {
        CTFontCopyPostScriptName(font(name, size: 12)) as String == name
    }
}
