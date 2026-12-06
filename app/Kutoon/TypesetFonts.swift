import CoreText
import EngineKit
import Foundation

/// The fonts used to typeset translations, chosen in Settings (⌘,) and stored in UserDefaults.
///
/// Fonts the user adds are copied into Application Support and registered for this process at
/// launch, so they work without installing them system-wide.
enum TypesetFonts {
    static let dialogueKey = "typesetDialogueFont"
    static let sfxKey = "typesetSfxFont"
    static let sfxSoftKey = "typesetSfxSoftFont"
    static let defaultDialogue = Typesetter.Fonts.standard.dialogue
    static let defaultSfx = Typesetter.Fonts.standard.sfx
    /// Soft SFX: the bundled sign-pen face closest to the reference scanlation, when registered.
    static var defaultSfxSoft: String { isInstalled(signPen) ? signPen : Typesetter.Fonts.standard.sfxSoft }
    static let signPen = "Yozai-Medium"

    /// Fonts the lettering of `regions` wants (their SFX art styles, the soft SFX face chosen in
    /// Settings or else the sign-pen default), whether or not this Mac has them.
    static func wanted(by regions: [ReviewRegion]) -> [String] {
        let sfx = regions.filter(Typesetter.isSfx)
        guard !sfx.isEmpty else { return [] }
        let styles = sfx.compactMap { r in ArtStyle.catalog.first { $0.id == r.sfxStyle }?.font }
        let soft = UserDefaults.standard.string(forKey: sfxSoftKey) ?? signPen
        let manual = sfx.compactMap { $0.typeset?.font }
        return [soft] + styles + manual
    }

    /// Current choice; falls back to the default when a stored font is no longer available.
    static var current: Typesetter.Fonts {
        let defaults = UserDefaults.standard
        let dialogue = defaults.string(forKey: dialogueKey).flatMap { isInstalled($0) ? $0 : nil } ?? defaultDialogue
        let sfx = defaults.string(forKey: sfxKey).flatMap { isInstalled($0) ? $0 : nil } ?? defaultSfx
        let soft = defaults.string(forKey: sfxSoftKey).flatMap { isInstalled($0) ? $0 : nil } ?? defaultSfxSoft
        return Typesetter.Fonts(dialogue: dialogue, sfx: sfx, sfxSoft: soft)
    }

    /// The fonts for a work's target language: traditional targets use the TC variant of each
    /// font when one is installed (PingFangSC-Regular → PingFangTC-Regular, STKaitiSC → STKaitiTC…).
    static func current(for target: String) -> Typesetter.Fonts {
        let base = current
        guard isTraditional(target) else { return base }
        return Typesetter.Fonts(
            dialogue: traditional(base.dialogue), sfx: traditional(base.sfx), sfxSoft: traditional(base.sfxSoft))
    }

    static func traditional(_ name: String) -> String {
        for (sc, tc) in [("SC-", "TC-"), ("SC", "TC"), ("-SC-", "-TC-")] where name.contains(sc) {
            let candidate = name.replacingOccurrences(of: sc, with: tc)
            if isInstalled(candidate) { return candidate }
        }
        return name  // e.g. FZLanTingHei GBK fonts also cover traditional characters
    }

    struct Choice: Identifiable, Hashable {
        let id: String  // PostScript name
        let title: String
    }

    struct Preset: Identifiable {
        let id: String
        let title: String
        let detail: String
        let fonts: Typesetter.Fonts
    }

    /// Common combinations; only those whose fonts are available are offered.
    static let presets: [Preset] = [
        Preset(id: "standard", title: "汉化常用", detail: "对白 苹方 常规 · 动作拟声词 楷体 特粗 · 喘息拟声词 悠哉（接近参考汉化稿）",
               fonts: Typesetter.Fonts(dialogue: defaultDialogue, sfx: defaultSfx, sfxSoft: defaultSfxSoft)),
        Preset(id: "weibei", title: "魏碑拟声词", detail: "对白 苹方 常规 · 动作拟声词 魏碑 粗 · 喘息拟声词 手札体 粗",
               fonts: Typesetter.Fonts(dialogue: "PingFangSC-Regular", sfx: "WeibeiSC-Bold", sfxSoft: "HannotateSC-W7")),
        Preset(id: "round", title: "圆润柔和", detail: "对白 圆体 常规 · 拟声词 圆体 粗（适合恋爱向）",
               fonts: Typesetter.Fonts(dialogue: "STYuanti-SC-Regular", sfx: "STYuanti-SC-Bold", sfxSoft: "STYuanti-SC-Regular")),
        Preset(id: "bold", title: "醒目粗黑", detail: "对白 兰亭黑 中黑 · 拟声词 兰亭黑 特黑",
               fonts: Typesetter.Fonts(dialogue: "FZLTZHK--GBK1-0", sfx: "FZLTTHK--GBK1-0", sfxSoft: "FZLTZHK--GBK1-0")),
        Preset(id: "hand", title: "手写感", detail: "对白 手札体 · 拟声词 翩翩体",
               fonts: Typesetter.Fonts(dialogue: "HannotateSC-W5", sfx: "HanziPenSC-W5", sfxSoft: "HannotateSC-W5")),
    ].filter { isInstalled($0.fonts.dialogue) && isInstalled($0.fonts.sfx) && isInstalled($0.fonts.sfxSoft) }

    /// Hand-picked macOS fonts, in order of preference.
    static let curated: [Choice] = [
        Choice(id: "PingFangSC-Regular", title: "苹方 常规"),
        Choice(id: "PingFangSC-Medium", title: "苹方 中等"),
        Choice(id: "PingFangSC-Semibold", title: "苹方 中粗"),
        Choice(id: "HiraginoSansGB-W3", title: "冬青黑体 W3"),
        Choice(id: "HiraginoSansGB-W6", title: "冬青黑体 W6"),
        Choice(id: "FZLTZHK--GBK1-0", title: "兰亭黑 中黑"),
        Choice(id: "FZLTTHK--GBK1-0", title: "兰亭黑 特黑"),
        Choice(id: "STYuanti-SC-Regular", title: "圆体 常规"),
        Choice(id: "STYuanti-SC-Bold", title: "圆体 粗"),
        Choice(id: "HannotateSC-W5", title: "手札体 常规"),
        Choice(id: "HannotateSC-W7", title: "手札体 粗"),
        Choice(id: "HanziPenSC-W5", title: "翩翩体 粗"),
        Choice(id: "DFWaWaSC-W5", title: "娃娃体"),
        Choice(id: "WeibeiSC-Bold", title: "魏碑 粗"),
        Choice(id: "STXingkaiSC-Bold", title: "行楷 粗"),
        Choice(id: "STKaitiSC-Black", title: "楷体 特粗"),
        Choice(id: "LongCang-Regular", title: "龙藏体（钢笔手写）"),
        Choice(id: "ZhiMangXing-Regular", title: "志莽行书（毛笔）"),
        Choice(id: "MaShanZheng-Regular", title: "马善政楷书（毛笔）"),
        Choice(id: "LiuJianMaoCao-Regular", title: "流江毛草（草书）"),
        Choice(id: "Yozai-Medium", title: "悠哉（签字笔手写）"),
        Choice(id: "Xiaolai", title: "小赖（圆润手写）"),
        Choice(id: "ChillZhuo", title: "寒蝉手拙体"),
    ].filter { isInstalled($0.id) }

    /// Lettering looks for one SFX, picked per region in the 排字 panel (those whose font is here).
    static var artStyles: [ArtStyle] { ArtStyle.catalog.filter(\.isAvailable) }

    // MARK: User fonts

    static var userFontsFolder: URL {
        URL.applicationSupportDirectory.appending(path: "Kutoon/Fonts", directoryHint: .isDirectory)
    }

    private static let fontExtensions: Set<String> = ["ttf", "otf", "ttc", "otc"]

    private static func userFontFiles() -> [URL] {
        let files = (try? FileManager.default.contentsOfDirectory(at: userFontsFolder, includingPropertiesForKeys: nil)) ?? []
        return files.filter { fontExtensions.contains($0.pathExtension.lowercased()) }
    }

    /// Registers every added (or downloaded) font for this process; call once at launch.
    static func registerUserFonts() {
        let files = userFontFiles()
        guard !files.isEmpty else { return }
        CTFontManagerRegisterFontURLs(files as CFArray, .process, true, nil)
    }

    /// Fonts the user added, by PostScript name.
    static func userFonts() -> [Choice] {
        userFontFiles().flatMap { url -> [Choice] in
            let descriptors = CTFontManagerCreateFontDescriptorsFromURL(url as CFURL) as? [CTFontDescriptor] ?? []
            return descriptors.compactMap { d in
                guard let name = CTFontDescriptorCopyAttribute(d, kCTFontNameAttribute) as? String else { return nil }
                let display = CTFontDescriptorCopyAttribute(d, kCTFontDisplayNameAttribute) as? String ?? name
                return Choice(id: name, title: display)
            }
        }
        .sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
    }

    enum AddError: LocalizedError {
        case notChinese(String)
        case unreadable(String)

        var errorDescription: String? {
            switch self {
            case .notChinese(let f): "「\(f)」不含简体中文字形，不能用来排字"
            case .unreadable(let f): "读不出「\(f)」里的字体"
            }
        }
    }

    /// Copies font files into the app's font folder and registers them. Returns the added fonts.
    static func add(_ urls: [URL]) throws -> [Choice] {
        try FileManager.default.createDirectory(at: userFontsFolder, withIntermediateDirectories: true)
        var added: [Choice] = []
        for url in urls {
            let descriptors = CTFontManagerCreateFontDescriptorsFromURL(url as CFURL) as? [CTFontDescriptor] ?? []
            guard let first = descriptors.first else { throw AddError.unreadable(url.lastPathComponent) }
            guard supportsChinese(CTFontCreateWithFontDescriptor(first, 12, nil)) else {
                throw AddError.notChinese(url.lastPathComponent)
            }
            let target = userFontsFolder.appending(path: url.lastPathComponent)
            if !FileManager.default.fileExists(atPath: target.path(percentEncoded: false)) {
                try FileManager.default.copyItem(at: url, to: target)
                CTFontManagerRegisterFontURLs([target] as CFArray, .process, true, nil)
            }
            for d in descriptors {
                guard let name = CTFontDescriptorCopyAttribute(d, kCTFontNameAttribute) as? String else { continue }
                let display = CTFontDescriptorCopyAttribute(d, kCTFontDisplayNameAttribute) as? String ?? name
                added.append(Choice(id: name, title: display))
            }
        }
        return added
    }

    // MARK: Installed fonts

    /// Every other installed font that can render simplified Chinese.
    static func others(excluding excluded: Set<String>) -> [Choice] {
        let collection = CTFontCollectionCreateFromAvailableFonts(nil)
        let descriptors = CTFontCollectionCreateMatchingFontDescriptors(collection) as? [CTFontDescriptor] ?? []
        var seen = excluded
        var out: [Choice] = []
        for d in descriptors {
            guard let name = CTFontDescriptorCopyAttribute(d, kCTFontNameAttribute) as? String,
                  !name.hasPrefix("."), seen.insert(name).inserted else { continue }
            let font = CTFontCreateWithFontDescriptor(d, 12, nil)
            guard supportsChinese(font) else { continue }
            out.append(Choice(id: name, title: CTFontCopyDisplayName(font) as String))
        }
        return out.sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
    }

    static func supportsChinese(_ font: CTFont) -> Bool {
        let sample = CFCharacterSetCreateWithCharactersInString(nil, "这是中文漫画嗯啊吧" as CFString)!
        return CFCharacterSetIsSupersetOfSet(CTFontCopyCharacterSet(font), sample)
    }

    static func isInstalled(_ name: String) -> Bool {
        CTFontCopyPostScriptName(CTFontCreateWithName(name as CFString, 12, nil)) as String == name
    }
}
