import AppKit
import CoreText
import EngineKit
import Foundation
import Observation

/// Fonts the lettering wants but this Mac does not have, fetched after the user agrees:
/// macOS's own downloadable fonts (翩翩体, 手札体, 魏碑… are not installed on every Mac) through
/// CoreText, the open fonts of the art styles from their official releases into the app's font
/// folder (registered for this process, like fonts the user adds).
@MainActor @Observable
final class FontDownloader {
    static let shared = FontDownloader()

    /// An open font: where its official release is and what it weighs.
    struct Source: Sendable {
        let font: String  // PostScript name
        let title: String
        let url: URL
        /// The font file inside a zip release; nil when `url` is the font itself.
        let member: String?
        let megabytes: Int
        let license: String
    }

    static let sources: [String: Source] = Dictionary(uniqueKeysWithValues: [
        Source(font: "Yozai-Medium", title: "悠哉字体",
               url: URL(string: "https://github.com/lxgw/yozai-font/releases/download/v0.868/Yozai-Medium.ttf")!,
               member: nil, megabytes: 15, license: "SIL OFL 1.1"),
        Source(font: "Xiaolai", title: "小赖字体",
               url: URL(string: "https://github.com/lxgw/kose-font/releases/download/v3.126/Xiaolai-Regular.ttf")!,
               member: nil, megabytes: 22, license: "SIL OFL 1.1"),
        Source(font: "LongCang-Regular", title: "龙藏体",
               url: URL(string: "https://github.com/google/fonts/raw/main/ofl/longcang/LongCang-Regular.ttf")!,
               member: nil, megabytes: 5, license: "SIL OFL 1.1"),
        Source(font: "ZhiMangXing-Regular", title: "志莽行书",
               url: URL(string: "https://github.com/google/fonts/raw/main/ofl/zhimangxing/ZhiMangXing-Regular.ttf")!,
               member: nil, megabytes: 4, license: "SIL OFL 1.1"),
        Source(font: "MaShanZheng-Regular", title: "马善政楷书",
               url: URL(string: "https://github.com/google/fonts/raw/main/ofl/mashanzheng/MaShanZheng-Regular.ttf")!,
               member: nil, megabytes: 6, license: "SIL OFL 1.1"),
        Source(font: "LiuJianMaoCao-Regular", title: "流江毛草",
               url: URL(string: "https://github.com/google/fonts/raw/main/ofl/liujianmaocao/LiuJianMaoCao-Regular.ttf")!,
               member: nil, megabytes: 5, license: "SIL OFL 1.1"),
    ].map { ($0.font, $0) })

    /// Fonts never downloaded nor shipped by the app (their licence is not a standard open one):
    /// the user imports them from a file they obtained themselves (user's decision, 2026-12-06).
    static let importOnly: [String: String] = ["ChillZhuo": "寒蝉手拙体"]

    /// Bumped whenever fonts were added: renders made before are stale.
    private(set) var installed = 0
    private(set) var downloading: Set<String> = []
    var lastError: String?
    /// Fonts the user declined this session: not asked about again until relaunch.
    var declined: Set<String> = []

    /// A readable name for the prompt.
    static func title(_ font: String) -> String {
        sources[font]?.title ?? importOnly[font] ?? ArtStyle.catalog.first { $0.font == font }?.title ?? font
    }

    /// "约 15 MB" for open fonts; macOS fonts are small and come from Apple.
    static func sizeNote(_ fonts: [String]) -> String {
        let mb = fonts.compactMap { sources[$0]?.megabytes }.reduce(0, +)
        return mb > 0 ? "约 \(mb) MB" : "由 macOS 下载"
    }

    /// The ones among `fonts` that are missing here and not declined yet.
    func missing(_ fonts: some Sequence<String>) -> [String] {
        var seen = Set<String>()
        return fonts.filter {
            !TypesetFonts.isInstalled($0) && !declined.contains($0) && Self.importOnly[$0] == nil && seen.insert($0).inserted
        }
    }

    /// Lets the user pick font files and registers them (for `importOnly` fonts).
    func importFonts() {
        let panel = NSOpenPanel()
        panel.title = "导入字体文件"
        panel.allowedContentTypes = [.font]
        panel.allowsMultipleSelection = true
        guard panel.runModal() == .OK else { return }
        do {
            _ = try TypesetFonts.add(panel.urls)
            installed += 1
        } catch {
            lastError = error.localizedDescription
        }
    }

    /// Fetches and registers `fonts`; the ones that fail are named in `lastError`.
    func download(_ fonts: [String]) async {
        lastError = nil
        var failed: [String] = []
        for font in fonts where !TypesetFonts.isInstalled(font) {
            downloading.insert(font)
            defer { downloading.remove(font) }
            do {
                if let source = Self.sources[font] {
                    try await fetch(source)
                } else {
                    try await Self.systemDownload(font)
                }
            } catch {
                declined.insert(font)  // not asked again this session
                failed.append("\(Self.title(font))：\(error.localizedDescription)")
            }
        }
        if !failed.isEmpty { lastError = "字体下载失败 — " + failed.joined(separator: "；") }
        installed += 1
    }

    private func fetch(_ source: Source) async throws {
        let (temp, response) = try await URLSession.shared.download(from: source.url)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw DownloadError.http }
        var file = temp
        if let member = source.member {
            let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
            try await Self.unzip(temp, into: folder)
            guard let found = FileManager.default.enumerator(at: folder, includingPropertiesForKeys: nil)?
                .compactMap({ $0 as? URL }).first(where: { $0.lastPathComponent == member })
            else { throw DownloadError.notInArchive }
            file = found
        }
        let named = FileManager.default.temporaryDirectory.appending(path: "\(source.font).\(file.pathExtension.isEmpty ? "ttf" : file.pathExtension)")
        try? FileManager.default.removeItem(at: named)
        try FileManager.default.moveItem(at: file, to: named)
        _ = try TypesetFonts.add([named])  // copied into the app's font folder and registered
        guard TypesetFonts.isInstalled(source.font) else { throw DownloadError.unexpectedFont }
    }

    private nonisolated static func unzip(_ archive: URL, into folder: URL) async throws {
        try await Task.detached {
            let process = Process()
            process.executableURL = URL(filePath: "/usr/bin/ditto")
            process.arguments = ["-x", "-k", archive.path(percentEncoded: false), folder.path(percentEncoded: false)]
            try process.run()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else { throw DownloadError.unzip }
        }.value
    }

    /// macOS's downloadable fonts (Apple's font assets), fetched by CoreText.
    private nonisolated static func systemDownload(_ font: String) async throws {
        let descriptor = CTFontDescriptorCreateWithAttributes([kCTFontNameAttribute: font] as CFDictionary)
        let ok: Bool = await withCheckedContinuation { continuation in
            var resumed = false
            let lock = NSLock()
            func finish(_ value: Bool) {
                lock.lock(); defer { lock.unlock() }
                guard !resumed else { return }
                resumed = true
                continuation.resume(returning: value)
            }
            let started = CTFontDescriptorMatchFontDescriptorsWithProgressHandler([descriptor] as CFArray, nil) { state, _ in
                switch state {
                case .didFinish: finish(true)
                case .didFailWithError: finish(false)
                default: break
                }
                return true
            }
            if !started { finish(false) }
        }
        guard ok, CTFontCopyPostScriptName(CTFontCreateWithName(font as CFString, 12, nil)) as String == font else {
            throw DownloadError.notAvailable
        }
    }

    enum DownloadError: LocalizedError {
        case http, unzip, notInArchive, unexpectedFont, notAvailable

        var errorDescription: String? {
            switch self {
            case .http: "下载地址没有返回字体文件"
            case .unzip: "解压失败"
            case .notInArchive: "压缩包里没有找到字体文件"
            case .unexpectedFont: "下载的文件不是预期的字体"
            case .notAvailable: "macOS 没有提供这个字体"
            }
        }
    }
}
