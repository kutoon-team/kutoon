import AppKit
import CoreText
import EngineKit
import Foundation
import Observation

/// Fonts the lettering wants but this Mac does not have. The app neither ships nor downloads
/// fonts (user's decision, 2026-12-19): it names the missing ones, says where they come from, and
/// imports the files the user picks into its font folder (registered for this process; the engine
/// reads the same folder).
@MainActor @Observable
final class FontImporter {
    static let shared = FontImporter()

    /// Where a font comes from, for the hint shown with the import button.
    struct Source: Sendable {
        let title: String
        /// The official release page (opened in the browser by the user, never fetched by the app).
        let page: URL?
        let license: String
    }

    static let sources: [String: Source] = [
        "Yozai-Medium": Source(title: "悠哉字体", page: URL(string: "https://github.com/lxgw/yozai-font/releases"), license: "SIL OFL 1.1"),
        "Xiaolai": Source(title: "小赖字体", page: URL(string: "https://github.com/lxgw/kose-font/releases"), license: "SIL OFL 1.1"),
        "LongCang-Regular": Source(title: "龙藏体", page: URL(string: "https://fonts.google.com/specimen/Long+Cang"), license: "SIL OFL 1.1"),
        "ZhiMangXing-Regular": Source(title: "志莽行书", page: URL(string: "https://fonts.google.com/specimen/Zhi+Mang+Xing"), license: "SIL OFL 1.1"),
        "MaShanZheng-Regular": Source(title: "马善政楷书", page: URL(string: "https://fonts.google.com/specimen/Ma+Shan+Zheng"), license: "SIL OFL 1.1"),
        "LiuJianMaoCao-Regular": Source(title: "流江毛草", page: URL(string: "https://fonts.google.com/specimen/Liu+Jian+Mao+Cao"), license: "SIL OFL 1.1"),
        "ChillZhuo": Source(title: "寒蝉手拙体", page: nil, license: "见字体作者的说明"),
    ]

    /// Bumped whenever fonts were added: renders made before are stale.
    private(set) var installed = 0
    var lastError: String?
    /// Fonts the user declined this session: not asked about again until relaunch.
    var declined: Set<String> = []

    /// A readable name.
    static func title(_ font: String) -> String {
        sources[font]?.title ?? ArtStyle.catalog.first { $0.font == font }?.title ?? font
    }

    /// Where to get `font`: an open font's official page, or macOS's Font Book for Apple's fonts.
    static func hint(_ font: String) -> String {
        if let source = sources[font] {
            if let page = source.page { return "\(source.title)（\(source.license)）：\(page.absoluteString)" }
            return "\(source.title)：请自行获取字体文件"
        }
        return "\(title(font))：macOS 自带，可在「字体册」里搜索并下载"
    }

    /// The ones among `fonts` that are missing here and not declined yet.
    func missing(_ fonts: some Sequence<String>) -> [String] {
        var seen = Set<String>()
        return fonts.filter { !TypesetFonts.isInstalled($0) && !declined.contains($0) && seen.insert($0).inserted }
    }

    /// Lets the user pick font files and registers them. True when something was imported.
    @discardableResult
    func importFonts() -> Bool {
        let panel = NSOpenPanel()
        panel.title = "导入字体文件"
        panel.allowedContentTypes = [.font]
        panel.allowsMultipleSelection = true
        guard panel.runModal() == .OK else { return false }
        do {
            _ = try TypesetFonts.add(panel.urls)
            installed += 1
            FontCache.refresh()
            return true
        } catch {
            lastError = error.localizedDescription
            return false
        }
    }
}
