import EngineKit
import SwiftUI

/// Details and actions for the selected region.
struct RegionInspector: View {
    @Bindable var session: ReviewSession
    let letterings: LetteringStore
    /// The editor shows the 译图 preview (manual lettering is visible live).
    let previewing: Bool

    var body: some View {
        if let region = session.selectedRegion {
            Form {
                if region.sfxHint, region.kind != .sfx {
                    Section {
                        Label("看起来像拟声词", systemImage: "waveform.badge.exclamationmark")
                            .foregroundStyle(RegionKind.sfx.color)
                        Text("这块文字很短或识别不出来，可能是画在画面上的拟声词。").font(.caption).foregroundStyle(.secondary)
                        HStack {
                            Button("改为拟声词") { Task { await session.acceptSfx([region.id]) } }
                                .help("把这个区域标为拟声词（润色时按拟声词处理）")
                            Button("不是拟声词") { Task { await session.dismissSfx(region.id) } }
                                .help("保留当前类型，去掉这条建议")
                        }
                    }
                }

                if region.kind != .sfx, session.hasText || region.sourceText != nil {
                    Section("原文") {
                        SourceTextEditor(region: region, session: session)
                            .id(region.id)
                    }
                }

                // The SFX picker only fills the translation below; 保存 there is what goes on the page.
                TranslationSections(
                    region: region, session: session, showSfx: isSfx(region) && session.hasText,
                    showTranslation: region.translation != nil || session.hasPolish
                )
                .id(region.id + "-translation")

                if region.displayText != nil, session.hasClean {
                    Section("排版") {
                        TypesetPanel(region: region, session: session, letterings: letterings, previewing: previewing)
                            .id(region.id + "-typeset")
                    }
                }

                if region.draftText != nil || (session.hasDraft && region.kind != .sfx && !region.sfxHint) {
                    Section("初译（本地 Hy-MT3）") {
                        DraftTextEditor(region: region, session: session)
                            .id(region.id + "-draft")
                    }
                }

                Section("类型") {
                    Picker("类型", selection: kindBinding(region)) {
                        ForEach(RegionKind.allCases, id: \.self) { kind in
                            Label(kind.title, systemImage: kind.symbol).tag(kind)
                        }
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .help("区域类型：气泡（1）· 文字（2）· 拟声词（3）")
                    Text("快捷键 1 / 2 / 3").font(.caption).foregroundStyle(.secondary)
                }

                Section("信息") {
                    LabeledContent("来源", value: region.origin == .manual ? "手动添加" : (region.edited ? "自动检测（已修改）" : "自动检测"))
                    if let score = region.score {
                        LabeledContent("置信度", value: score.formatted(.percent.precision(.fractionLength(0))))
                    }
                    if let box = region.bubbleBox { LabeledContent("气泡框", value: describe(box)) }
                    if let box = region.textBox { LabeledContent("文字框", value: describe(box)) }
                    if region.kind == .bubble, region.textBox == nil {
                        Text("未检测到文字：OCR 时会识别整个气泡内部").font(.caption).foregroundStyle(.secondary)
                    }
                }

                Section {
                    if region.kind == .bubble, region.textBox != nil {
                        Button("清除文字框", systemImage: "eraser") {
                            Task {
                                await session.apply("清除文字框", [.update(RegionUpdate(id: region.id, clearTextBox: true))])
                            }
                        }
                        .help("去掉这个气泡里的文字框；OCR 时改为识别整个气泡内部")
                    }
                    Button("删除区域", systemImage: "trash", role: .destructive) { Task { await session.delete(region.id) } }
                        .help("删除这个区域（Delete）；以后重新检测也不会再加回来")
                    Text("快捷键 Delete 删除 · 方向键移动（Shift 每次 10 点）").font(.caption).foregroundStyle(.secondary)
                }
            }
            .formStyle(.grouped)
        } else if session.hasClean {
            GlobalTypesetPanel(session: session, letterings: letterings)
        } else {
            ContentUnavailableView(
                "未选择区域",
                systemImage: "rectangle.dashed",
                description: Text("点选图上的框可修改类型或删除；漏检的地方用 B / T / S 画框补上")
            )
        }
    }

    private func isSfx(_ region: ReviewRegion) -> Bool {
        region.kind == .sfx || region.sfxHint || region.sfxReading != nil || region.sfxRead != nil
    }

    private func kindBinding(_ region: ReviewRegion) -> Binding<RegionKind> {
        Binding(get: { region.kind }, set: { kind in Task { await session.setKind(region.id, kind) } })
    }

    private func describe(_ box: Box) -> String {
        "\(Int(box.x0)), \(Int(box.y0))  \(Int(box.x1 - box.x0))×\(Int(box.y1 - box.y0))"
    }
}


/// Editable recognized text; saved explicitly so a half-typed correction is never sent.
private struct SourceTextEditor: View {
    let region: ReviewRegion
    let session: ReviewSession
    @State private var draft: String

    init(region: ReviewRegion, session: ReviewSession) {
        self.region = region
        self.session = session
        _draft = State(initialValue: region.sourceText ?? "")
    }

    private var changed: Bool { draft != (region.sourceText ?? "") }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            TextEditor(text: $draft)
                .font(.system(size: 15))
                .frame(minHeight: 70, maxHeight: 160)
                .scrollContentBackground(.hidden)
                .padding(4)
                .background(.background, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
                .help("识别出的韩文原文，可直接修改；每行对应图中的一行")
            HStack {
                if region.textEdited {
                    Label("已人工修改", systemImage: "pencil").font(.caption).foregroundStyle(.secondary)
                        .help("重新识别不会覆盖人工修改过的原文")
                } else if let confidence = region.ocrConfidence {
                    Text("识别置信度 \(confidence.formatted(.percent.precision(.fractionLength(0))))")
                        .font(.caption)
                        .foregroundStyle(confidence < 0.5 ? .orange : .secondary)
                } else if region.sourceText == nil {
                    Text("未识别出文字").font(.caption).foregroundStyle(.orange)
                }
                Spacer()
                if changed {
                    Button("还原") { draft = region.sourceText ?? "" }
                        .help("放弃修改")
                }
                Button("保存") { Task { await session.setSourceText(region.id, draft) } }
                    .keyboardShortcut("s", modifiers: .command)
                    .disabled(!changed)
                    .help("保存修改后的原文（⌘S）")
            }
        }
        .onChange(of: region.sourceText) { _, new in draft = new ?? "" }
    }
}


/// Editable machine draft; saved explicitly. A corrected draft is never overwritten by re-drafting.
private struct DraftTextEditor: View {
    let region: ReviewRegion
    let session: ReviewSession
    @State private var draft: String

    init(region: ReviewRegion, session: ReviewSession) {
        self.region = region
        self.session = session
        _draft = State(initialValue: region.draftText ?? "")
    }

    private var changed: Bool { draft != (region.draftText ?? "") }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            TextEditor(text: $draft)
                .font(.system(size: 15))
                .frame(minHeight: 60, maxHeight: 140)
                .scrollContentBackground(.hidden)
                .padding(4)
                .background(.background, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
                .help("本地模型的初译，会作为润色的输入；可以直接修改")
            HStack {
                if region.draftEdited {
                    Label("已人工修改", systemImage: "pencil").font(.caption).foregroundStyle(.secondary)
                        .help("重新初译不会覆盖人工修改过的初译")
                } else if region.draftIsStale {
                    Label("原文改过，初译已过期", systemImage: "exclamationmark.arrow.circlepath")
                        .font(.caption).foregroundStyle(.orange)
                        .help("重新初译会按新的原文再译一次")
                } else if region.draftText == nil {
                    Text("还没有初译").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if changed {
                    Button("还原") { draft = region.draftText ?? "" }
                        .help("放弃修改")
                }
                Button("重译", systemImage: "arrow.clockwise") { Task { await session.redraft([region.id]) } }
                    .labelStyle(.titleAndIcon)
                    .disabled(session.isDetecting || !session.translationAllowed || (region.sourceText ?? "").isEmpty)
                    .help("只把这一句重新交给本地模型初译（会覆盖你改过的初译）")
                Button("保存") { Task { await session.setDraftText(region.id, draft) } }
                    .disabled(!changed)
                    .help("保存修改后的初译")
            }
        }
        .onChange(of: region.draftText) { _, new in draft = new ?? "" }
    }
}


/// The final text that will be typeset. Saved explicitly; a corrected one is never re-polished.
/// What the 译文（最终）box holds before 保存: typed text, or a rendering picked in the SFX
/// section (with the Korean it belongs to). Shared by both sections of one region.
@MainActor
@Observable
final class TranslationDraft {
    var text: String
    /// SFX Korean chosen above; nil when the reviewer did not pick one.
    var ko: String?
    /// The dictionary rendering last put into the box, and how it reads in the box: a chip shows
    /// as picked only while the box still holds exactly that text.
    var pickedFrom: String?
    var pickedText: String?
    /// Bumped when text is put into the box from outside (a picked rendering): rebuilds the text
    /// view, which does not show a new value while it has keyboard focus.
    var revision = 0

    init(region: ReviewRegion) {
        text = region.translation ?? ""
    }

    /// Fills the box from the SFX picker; the reviewer can still edit it, and 保存 applies it.
    func fill(_ value: String, from dictionaryText: String?, ko: String?) {
        text = value
        pickedFrom = dictionaryText
        pickedText = value
        self.ko = ko
        revision += 1
    }

    func isPicked(_ dictionaryText: String) -> Bool {
        pickedFrom == dictionaryText && pickedText == text
    }
}

/// The 拟声词 picker and the 译文（最终）editor of one region, sharing one draft.
private struct TranslationSections: View {
    let region: ReviewRegion
    let session: ReviewSession
    let showSfx: Bool
    let showTranslation: Bool
    @State private var draft: TranslationDraft

    init(region: ReviewRegion, session: ReviewSession, showSfx: Bool, showTranslation: Bool) {
        self.region = region
        self.session = session
        self.showSfx = showSfx
        self.showTranslation = showTranslation
        _draft = State(initialValue: TranslationDraft(region: region))
    }

    var body: some View {
        if showSfx {
            Section("拟声词") {
                SfxQuickEntry(region: region, session: session, draft: draft)
            }
        }
        if showTranslation || showSfx {
            Section("译文（最终）") {
                TranslationEditor(region: region, session: session, draft: draft)
            }
        }
    }
}

private struct TranslationEditor: View {
    let region: ReviewRegion
    let session: ReviewSession
    @Bindable var draft: TranslationDraft
    @AppStorage("sfxRememberByDefault") private var remember = true

    private var text: String {
        get { draft.text }
        nonmutating set { draft.text = newValue }
    }

    private var pendingKo: String? {
        guard let ko = draft.ko?.trimmingCharacters(in: .whitespaces), !ko.isEmpty else { return nil }
        return ko == region.sfxReading ? nil : ko
    }

    private var changed: Bool { text != (region.translation ?? "") || pendingKo != nil }

    /// A guessed or flagged SFX translation nobody has checked yet (it is in 待确认拟声词).
    private var awaitingConfirmation: Bool {
        let isSfx = region.kind == .sfx || region.sfxHint || region.sfxReading != nil || region.sfxRead != nil
        return isSfx && !region.translationEdited && region.translation != nil
            && (region.sfxGuessed || region.polishNote != nil)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if region.sfxReading != nil || region.sfxGuessed {
                HStack(spacing: 6) {
                    if let reading = region.sfxReading {
                        Text("拟声词：\(reading)").font(.callout)
                            .help("DeepSeek 判断画面上写的韩文")
                    }
                    if region.sfxGuessed {
                        Label("推测", systemImage: "questionmark.circle.fill")
                            .font(.caption.bold())
                            .foregroundStyle(.orange)
                            .help("OCR 认不出，这是 DeepSeek 根据前后文和字形推测的，请对照画面确认")
                    }
                }
            }
            PlainTextEditor(text: $draft.text)
                .font(.system(size: 16, weight: .medium))
                .frame(minHeight: 60, maxHeight: 140)
                .scrollContentBackground(.hidden)
                .padding(4)
                .background(.background, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
                .help("最终嵌字用的中文；每一行对应图中的一行")
            if let meaning = region.polishMeaning {
                Label(meaning, systemImage: "text.bubble")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .help("DeepSeek 对这句话的理解（谁对谁说、什么意思）。理解错了，译文多半也错，可据此判断是否要改")
            }
            if region.translation != nil, !region.translationEdited, region.draftText != nil, region.sfxReading == nil {
                if let change = region.polishChange {
                    Label("DeepSeek 修改：\(change)", systemImage: "pencil.and.outline")
                        .font(.caption)
                        .foregroundStyle(.blue)
                        .help("DeepSeek 只在初译有明确问题时才改，这里是它说明的问题和改法；不认同可以直接改回初译")
                } else if region.polishMeaning != nil {
                    Label("DeepSeek 认可初译，未改动", systemImage: "checkmark.circle")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .help("初译意思准确、读得通，润色时原样保留")
                }
            }
            if let note = region.polishNote {
                Label(note, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange)
            }
            HStack {
                if region.translationEdited {
                    Label("已人工修改", systemImage: "pencil").font(.caption).foregroundStyle(.secondary)
                        .help("整话重新润色不会覆盖人工修改过的译文；单句「重新润色」会")
                } else if region.translation == nil {
                    Text("还没有译文").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if changed {
                    Button("还原") {
                        draft.fill(region.translation ?? "", from: nil, ko: nil)
                    }
                        .help("放弃修改")
                }
                Button("重新润色", systemImage: "sparkles") { Task { await session.repolish([region.id]) } }
                    .labelStyle(.titleAndIcon)
                    .disabled(session.isDetecting || !session.translationAllowed)
                    .help("只把这一句重新交给 DeepSeek 润色，整话原文作上下文（会覆盖你改过的译文）")
                if let ko = pendingKo {
                    Text("拟声词记为 \(ko)").font(.caption).foregroundStyle(.secondary)
                }
                if awaitingConfirmation && !changed {
                    Button("确认", systemImage: "checkmark") { Task { await session.confirmSfxTranslations([region.id]) } }
                        .labelStyle(.titleAndIcon)
                        .keyboardShortcut(.return, modifiers: [.command, .option])
                        .help("译文没问题：标为已确认，移出「待确认拟声词」，以后整话润色也不会再改它（⌥⌘↩）")
                }
                Button("保存", action: save)
                    .disabled(!changed)
                    .help("保存修改后的译文")
            }
        }
        .onChange(of: region.translation) { _, new in
            draft.fill(new ?? "", from: nil, ko: nil)
        }
    }

    /// Writes what the box holds. With an SFX picked above, its Korean goes on the region too and,
    /// when 「记入韩语拟声词表」 is on, the pair into the dictionary.
    private func save() {
        let value = text, ko = draft.ko ?? region.sfxReading ?? region.sfxRead
        if let ko, draft.ko != nil || remember && (region.kind == .sfx || region.sfxHint) {
            let remember = self.remember
            Task { await session.confirmSfx(region.id, ko: ko, zh: value, remember: remember) }
        } else {
            Task { await session.setTranslation(region.id, value) }
        }
    }
}
