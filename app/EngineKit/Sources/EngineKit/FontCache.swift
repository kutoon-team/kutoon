import CoreText
import Foundation

/// Every CTFont the typesetter uses, created once per (name, size) and shared across threads.
///
/// Two traps this avoids:
/// - Asking CoreText for a font Apple ships on demand (楷体 特粗, 魏碑, 行楷…) that is not
///   downloaded yet starts a synchronous download and waits on its UI: on a machine without a
///   session (CI) forever, on the user's Mac for the whole download, on a render thread. Fonts are
///   only created when already installed; downloads stay with the app's font downloader.
/// - A dozen threads creating cold fonts at once could all wait forever on fontd's XPC reply
///   (every cooperative thread in `XTCopyPropertiesForFont`, 2026-12-17). Creating and warming each
///   font under one lock keeps those calls one at a time; CTFont objects are then safe to share.
public enum FontCache {
    private struct Key: Hashable {
        let name: String
        let size: CGFloat
    }

    /// Drawn in place of a font that is not installed (covers Chinese, Korean and Latin).
    public static let fallbackName = "PingFangSC-Regular"
    /// How long a list of installed fonts is trusted before a missing name looks again.
    private static let refreshInterval: TimeInterval = 2

    private static let lock = NSLock()
    nonisolated(unsafe) private static var fonts: [Key: CTFont] = [:]
    nonisolated(unsafe) private static var installed: Set<String> = []
    nonisolated(unsafe) private static var listedAt: Date = .distantPast

    public static func font(_ name: String, size: CGFloat) -> CTFont {
        let key = Key(name: name, size: size)
        lock.lock()
        defer { lock.unlock() }
        if let hit = fonts[key] { return hit }
        guard installedLocked(name) else {
            let fallback = Key(name: fallbackName, size: size)
            if let hit = fonts[fallback] { return hit }
            let font = makeLocked(fallbackName, size: size)
            fonts[fallback] = font
            return font
        }
        let font = makeLocked(name, size: size)
        if fonts.count > 2000 { fonts.removeAll() }
        fonts[key] = font
        return font
    }

    /// Whether a font with exactly this PostScript name is installed (never starts a download).
    public static func isInstalled(_ name: String) -> Bool {
        lock.withLock { installedLocked(name) }
    }

    /// Forget the list of installed fonts (after registering or downloading one).
    public static func refresh() {
        lock.withLock { listedAt = .distantPast }
    }

    private static func installedLocked(_ name: String) -> Bool {
        if installed.contains(name) { return true }
        // A font imported or downloaded since the last look shows up within `refreshInterval`.
        guard Date.now.timeIntervalSince(listedAt) > refreshInterval else { return false }
        installed = Set((CTFontManagerCopyAvailablePostScriptNames() as? [String]) ?? [])
        listedAt = .now
        return installed.contains(name)
    }

    private static func makeLocked(_ name: String, size: CGFloat) -> CTFont {
        let font = CTFontCreateWithName(name as CFString, size, nil)
        // Shaping a line resolves the font's script properties (and fallbacks) now, serially.
        let sample = CFAttributedStringCreate(nil, "国가あA!…" as CFString, [kCTFontAttributeName: font] as CFDictionary)!
        _ = CTLineGetTypographicBounds(CTLineCreateWithAttributedString(sample), nil, nil, nil)
        return font
    }
}
