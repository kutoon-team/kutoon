import EngineKit
import SwiftUI

/// Settings keys for the languages a newly opened work starts with.
enum LanguageDefaults {
    static let sourceKey = "defaultSourceLanguage"
    static let targetKey = "defaultTargetLanguage"
    /// Shown before a work is loaded (the engine lists the same codes).
    static let sources: [(String, String, Bool)] = [("ko", "韩语", true), ("ja", "日语", false), ("en", "英语", false), ("zh", "中文", false)]
    static let targets: [(String, String)] = [
        ("zh-Hans", "简体中文"), ("zh-Hant", "繁體中文"), ("zh-TW", "繁體中文（台灣用語）"), ("zh-HK", "繁體中文（香港）"),
    ]
}

/// The work's languages, shown at the top of the 术语 panel (both are properties of the work).
struct WorkLanguageSection: View {
    @Bindable var session: ReviewSession
    @State private var convertExisting = true

    var body: some View {
        Section {
            if let work = session.work {
                HStack(spacing: 16) {
                    Picker("原文语言", selection: Binding(
                        get: { work.settings.sourceLanguage },
                        set: { code in Task { await session.setLanguages(source: code, target: work.settings.targetLanguage, convertChapter: false) } }
                    )) {
                        ForEach(work.sources) { option in
                            Text(option.supported ? option.name : "\(option.name)（即将支持）").tag(option.code)
                                .selectionDisabled(!option.supported)
                        }
                    }
                    .help("漫画原文的语言：决定文字识别、拟声词表和翻译提示词")
                    Picker("译文语言", selection: Binding(
                        get: { work.settings.targetLanguage },
                        set: { code in
                            let convert = convertExisting
                            Task { await session.setLanguages(source: work.settings.sourceLanguage, target: code, convertChapter: convert) }
                        }
                    )) {
                        ForEach(work.targets) { option in
                            Text(option.supported ? option.name : "\(option.name)（即将支持）").tag(option.code)
                                .selectionDisabled(!option.supported)
                        }
                    }
                    .help("繁体目标：翻译和润色仍用简体完成，最后用 OpenCC 转换（台灣用語会同时换用词，如 软件→軟體）")
                }
                Toggle("切换译文语言时，同时转换本话已有译文", isOn: $convertExisting)
                    .toggleStyle(.checkbox)
                    .font(.callout)
                    .help("只转换文字，不改「人工修改过」等标记；其他章节打开后可在这里再转换")
                if session.hasPolish {
                    Button("把本话译文转换为\(work.targetName(work.settings.targetLanguage))") {
                        Task { await session.convertTranslations(to: work.settings.targetLanguage) }
                    }
                    .buttonStyle(.link)
                    .help("这一话的译文还是旧的简繁体时用")
                }
            } else {
                ProgressView().controlSize(.small)
            }
        } header: {
            Text("作品语言")
        } footer: {
            Text("按作品保存，所有章节共用。目前支持韩语漫画，日语、英语即将支持。")
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}
