import AppKit
import EngineKit
import SwiftUI

/// Review screen for one chapter: region list, strip editor, inspector.
struct ReviewView: View {
    @Environment(AppModel.self) private var app
    @Bindable var session: ReviewSession
    @State private var tool: EditorTool = .select
    @State private var zoom = 1.0
    @State private var showInspector = true
    @State private var readProgress = 0.0
    @State private var showGlossary = false
    @State private var imageMode: StripEditorView.ImageMode = .original
    @State private var exporting: String?
    @State private var letterings = LetteringStore()
    @State private var showFind = false
    /// Fonts this chapter's lettering wants that are not here yet (asked once per session).
    @State private var missingFonts: [String] = []
    @AppStorage(LanguageDefaults.sourceKey) private var defaultSource = "ko"
    @AppStorage(LanguageDefaults.targetKey) private var defaultTarget = "zh-Hans"

    var body: some View {
        NavigationSplitView {
            RegionListView(session: session, layout: session.layout)
                .navigationSplitViewColumnWidth(min: 200, ideal: 240)
        } detail: {
            // The banners sit above the detail column in their own rows: as a safe-area inset on
            // the split view they covered (and blocked clicks on) the brush bar and the sidebar.
            VStack(spacing: 0) {
                banners
                detail.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
                .inspector(isPresented: $showInspector) {
                    RegionInspector(
                        session: session, letterings: letterings,
                        previewing: session.hasClean && imageMode == .translated
                    )
                        .inspectorColumnWidth(min: 240, ideal: 280)
                }
        }
        .navigationTitle(chapterTitle)
        .navigationSubtitle(subtitle)
        .toolbar { toolbar }
        .sheet(isPresented: $showGlossary) { GlossaryView(session: session) }
        .sheet(isPresented: $showFind) { FindReplaceView(session: session) }
        .onChange(of: session.document?.revision, initial: true) { _, _ in askForMissingFonts() }
        .alert("排字要用的字体还没有", isPresented: Binding(
            get: { !missingFonts.isEmpty }, set: { if !$0 { missingFonts = [] } }
        )) {
            Button("自动下载") {
                let fonts = missingFonts
                Task { await FontDownloader.shared.download(fonts) }
            }
            Button("以后再说", role: .cancel) { FontDownloader.shared.declined.formUnion(missingFonts) }
        } message: {
            Text("本话拟声词的艺术字要用：\(missingFonts.map(FontDownloader.title).joined(separator: "、"))"
                 + "（\(FontDownloader.sizeNote(missingFonts))）。是否自动下载？下载后译图和导出会自动用上。")
        }
        .alert("字体下载失败", isPresented: Binding(
            get: { FontDownloader.shared.lastError != nil }, set: { if !$0 { FontDownloader.shared.lastError = nil } }
        )) {
            Button("好") {}
        } message: {
            Text(FontDownloader.shared.lastError ?? "")
        }
        .task {
            await session.loadGlossary()
            // A work opened for the first time takes the default languages from Settings.
            if let work = session.work, !work.saved {
                await session.setLanguages(source: defaultSource, target: defaultTarget, convertChapter: false)
            }
        }
    }

    private func askForMissingFonts() {
        guard missingFonts.isEmpty, let regions = session.document?.regions else { return }
        let downloader = FontDownloader.shared
        missingFonts = downloader.missing(TypesetFonts.wanted(by: regions)).filter { !downloader.downloading.contains($0) }
    }

    @ViewBuilder
    private var detail: some View {
        if let layout = session.layout {
            StripEditorView(
                session: session, imageMode: session.hasClean ? imageMode : .original,
                layout: layout, letterings: letterings, tool: $tool, zoom: $zoom, readProgress: $readProgress
            )
        } else if session.lastError != nil {
            ContentUnavailableView("无法打开这一话", systemImage: "exclamationmark.triangle")
        } else {
            ProgressView("正在读取…")
        }
    }

    /// "第01话" rather than "raw" for the usual <series>/<chapter>/raw layout.
    private var chapterTitle: String { ChapterExport.chapterTitle(path: session.path) }

    private var subtitle: String {
        guard session.layout != nil else { return "" }
        let languages = session.work.map {
            "\($0.sourceName($0.settings.sourceLanguage).prefix(1))→\(shortTargetName($0.settings.targetLanguage)) · "
        } ?? ""
        return languages + subtitleBody
    }

    private var subtitleBody: String {
        guard session.document?.detection != nil || !session.regions.isEmpty else { return "尚未检测" }
        let count = "\(session.regions.count) 个区域"
        if session.isReviewComplete {
            let hints = session.sfxSuggestions.count
            if let polish = session.document?.polish {
                let guessed = session.guessedSfx.count
                return "\(count) · 已润色 \(polish.polished)" + (polish.failed > 0 ? "（\(polish.failed) 个失败）" : "")
                    + (guessed > 0 ? " · \(guessed) 个拟声词为推测" : "")
            }
            if let draft = session.document?.draft {
                return "\(count) · 已初译 \(draft.drafted)" + (draft.failed > 0 ? "（\(draft.failed) 个失败）" : "")
                    + (hints > 0 ? " · \(hints) 个疑似拟声词待确认" : "")
            }
            if session.hasText { return "\(count) · 已识别" + (hints > 0 ? " · \(hints) 个疑似拟声词待确认" : "") }
            return "\(count) · 审查完成"
        }
        return "\(count) · 已看到 \(Int((readProgress * 100).rounded()))%"
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        ToolbarItemGroup(placement: .navigation) {
            Button("打开…", systemImage: "folder") { app.chooseChapter() }
                .help("打开另一话")
            Button {
                app.openLibrary(path: session.path)
            } label: {
                if let library = app.library, library.isRunning {
                    Label("作品 \(Int(library.fraction * 100))%", systemImage: "books.vertical.fill")
                } else {
                    Label("作品", systemImage: "books.vertical")
                }
            }
            .labelStyle(.titleAndIcon)
            .help("这部漫画的全部章节：进度一览、批量检测、批量翻译（⇧⌘L）")
            .keyboardShortcut("l", modifiers: [.command, .shift])
        }
        ToolbarItem(placement: .principal) {
            // Separate toggles (not a segmented picker) so every tool gets its own tooltip.
            ControlGroup {
                ForEach(EditorTool.allCases) { item in
                    Toggle(isOn: Binding(get: { tool == item }, set: { if $0 { tool = item } })) {
                        Label(item.title, systemImage: item.symbol)
                    }
                    .help(item.help)
                    .disabled(item == .brush && !session.hasClean)
                }
            }
            .toggleStyle(.button)
        }
        ToolbarItemGroup(placement: .primaryAction) {
            if let job = session.job, !job.state.isFinished {
                Group {
                    if let fraction = job.fraction {
                        ProgressView(value: fraction)
                    } else {
                        ProgressView()  // no measurable progress yet (e.g. DeepSeek still thinking)
                            .progressViewStyle(.linear)
                    }
                }
                .frame(width: 110)
                .padding(.leading, 10)
                if job.stage == "think" {
                    Text("思考中").font(.caption).foregroundStyle(.secondary)
                }
                Color.clear.frame(width: 10, height: 1)  // keep clear of the toolbar group's rounded edge
                .help("进行中：\(stageTitle(job.stage))" + (job.fraction.map { "（\(Int($0 * 100))%）" } ?? ""))
            }
            if session.isReviewComplete {
                Button("重审", systemImage: "checkmark.seal.fill") {
                    Task { await session.setReviewComplete(false) }
                }
                .tint(.green)
                .labelStyle(.titleAndIcon)
                .help("这一话已审查完成；点击可重新打开")
            } else {
                Button("审完", systemImage: "checkmark.seal") {
                    Task { await session.setReviewComplete(true) }
                }
                .keyboardShortcut(.return, modifiers: .command)
                .labelStyle(.titleAndIcon)
                .disabled(session.regions.isEmpty || session.isDetecting)
                .help("完成审查：看完整话、补漏删错后点这里（⌘↩）；之后重新检测不会改动这些区域")
            }

            Button("识别", systemImage: "text.viewfinder") {
                Task { await session.recognizeText() }
            }
            .keyboardShortcut("r", modifiers: [.command, .shift])
            .labelStyle(.titleAndIcon)
            .disabled(!session.isReviewComplete || session.isDetecting)
            .help(session.isReviewComplete
                ? (session.hasText ? "重新" : "") + "识别每个区域的韩文原文（⇧⌘R）；拟声词和人工改过的原文会跳过"
                : "先完成审查，才能识别文字")

            Button("初译", systemImage: "character.bubble") {
                guard session.translationAllowed else { showGlossary = true; return }
                Task { await session.draftTranslate() }
            }
            .labelStyle(.titleAndIcon)
            .keyboardShortcut("t", modifiers: [.command, .shift])
            .disabled(!translationReachable || session.isDetecting)
            .help(draftHelp)

            Button("润色", systemImage: "sparkles") {
                guard session.translationAllowed else { showGlossary = true; return }
                Task { await session.polish() }
            }
            .labelStyle(.titleAndIcon)
            .keyboardShortcut("p", modifiers: [.command, .shift])
            .disabled(!translationReachable || session.isDetecting)
            .help(polishHelp)

            Button("去字", systemImage: "eraser.line.dashed") {
                Task {
                    await session.cleanImages()
                    imageMode = .clean
                }
            }
            .labelStyle(.titleAndIcon)
            .disabled(!session.isReviewComplete || !session.hasPolish || session.isDetecting)
            .help(session.hasPolish
                ? (session.hasClean ? "重新去字：" : "") + "把有译文的区域里的原文擦掉，生成干净底图（约 2 分钟）；原图不会被改动。注意：漏删的误检区域也会被擦掉"
                : "先润色，再去字")

            Picker("显示", selection: $imageMode) {
                ForEach(StripEditorView.ImageMode.allCases) { mode in Text(mode.title).tag(mode) }
            }
            .pickerStyle(.segmented)
            .fixedSize()
            .disabled(!session.hasClean)
            .help(session.hasClean
                ? "原图：未处理的原图 · 去字：擦掉原文后的底图 · 译图：排好中文的最终效果（与导出一致）"
                : "去字后才能切换")

            Button(exporting ?? "导出", systemImage: "square.and.arrow.up") { export() }
                .labelStyle(.titleAndIcon)
                .disabled(!session.hasClean || exporting != nil || session.isDetecting)
                .help("导出到漫画目录：\(seriesFolder.lastPathComponent)/\(Self.exportFolderName)/\(ChapterExport.exportName(path: session.path, target: session.targetLanguage))/（每张切片一个 JPG，文件夹名已翻译）；再次导出会覆盖这一话上次的结果，原图不会被改动")

            Button("替换", systemImage: "magnifyingglass") { showFind = true }
                .labelStyle(.titleAndIcon)
                .keyboardShortcut("f", modifiers: .command)
                .disabled(session.regions.isEmpty)
                .help("在这一话的译文 / 初译 / 原文里查找替换，管理本作品的替换规则（⌘F）")

            Button("术语", systemImage: "person.text.rectangle") { showGlossary = true }
                .labelStyle(.titleAndIcon)
                .keyboardShortcut("g", modifiers: [.command, .shift])
                .help(glossaryHelp)

            Menu {
                Button("重新检测（恢复我删掉的 \(session.deletedCount) 个区域）", systemImage: "arrow.uturn.backward") {
                    Task { await session.detect(restoreDeleted: true) }
                }
                .disabled(session.deletedCount == 0)
            } label: {
                Label("检测", systemImage: "wand.and.stars")
            } primaryAction: {
                Task { await session.detect() }
            }
            .keyboardShortcut("d", modifiers: [.command, .shift])
            .labelStyle(.titleAndIcon)
            .disabled(session.isDetecting || session.layout == nil)
            .help((session.regions.isEmpty ? "" : "重新") + "自动检测气泡和文字（⇧⌘D）；手动添加、改过的区域以及审查完成后的区域都会保留。你删掉的自动区域不会再出现"
                + (session.deletedCount > 0 ? "（已删 \(session.deletedCount) 个；点右侧箭头可「恢复我删掉的区域」后重新检测）" : ""))

            Menu {
                Button("标准") { zoom = 1 }
                Button("放大") { zoom = min(3, zoom * 1.25) }
                Button("缩小") { zoom = max(0.4, zoom / 1.25) }
            } label: {
                Label("\(Int(zoom * 100))%", systemImage: "plus.magnifyingglass")
            }
            .help("缩放（当前 \(Int(zoom * 100))%）：标准 / 放大 / 缩小")

            Button("详情", systemImage: "sidebar.trailing") { showInspector.toggle() }
                .help(showInspector ? "隐藏右侧检查器" : "显示右侧检查器（选中区域的类型和信息）")
        }
    }

    @ViewBuilder
    private var banners: some View {
        VStack(spacing: 0) {
            if session.stale {
                Banner(text: "这一话的图片文件有变化，区域位置可能不再准确", symbol: "exclamationmark.triangle", tint: .orange)
            }
            if let error = session.lastError {
                Banner(text: message(for: error), symbol: "xmark.octagon", tint: .red) { session.clearError() }
            }
        }
    }

    private var seriesFolder: URL {
        ChapterExport.seriesFolder(chapterPath: session.path, root: session.glossary?.seriesRoot)
    }

    private func export() {
        guard let job = ChapterExport(session: session, seriesRoot: session.glossary?.seriesRoot) else { return }
        exporting = "导出…"
        Task.detached(priority: .userInitiated) {
            let result = Result { try job.run { done, total in Task { @MainActor in exporting = "\(done)/\(total)" } } }
            await MainActor.run {
                exporting = nil
                switch result {
                case .success: NSWorkspace.shared.activateFileViewerSelecting([job.output])
                case .failure(let error): session.reportError(.decoding(error.localizedDescription))
                }
            }
        }
    }

    static let exportFolderName = ChapterExport.folderName

    /// Translation buttons stay clickable before extraction: they then open the glossary panel.
    private var translationReachable: Bool {
        session.isReviewComplete && session.hasText && session.glossary?.check?.minorHit != true
    }

    private var draftHelp: String {
        if session.glossary?.check?.minorHit == true { return "这一话命中未成年人内容检查，不进行翻译" }
        if !session.isReviewComplete || !session.hasText { return "先完成审查并识别文字" }
        if !session.translationAllowed { return "这一话还没提取人物与术语（也是翻译前的内容安全检查）：点击打开「术语」面板去提取" }
        if !ModelSettings.localDraft {
            return "已设置跳过本地初译：这一步只让 Gemini 看图翻译拟声词（⇧⌘T）；对白在「润色」时由 DeepSeek 直接翻译"
        }
        return (session.hasDraft ? "重新初译：" : "") + "用本机 Hy-MT2 逐个区域初译（⇧⌘T），注入命中的人名和术语；拟声词和你改过的初译会跳过"
    }

    private var polishHelp: String {
        if session.glossary?.check?.minorHit == true { return "这一话命中未成年人内容检查，不进行翻译" }
        if !session.isReviewComplete || !session.hasText { return "先完成审查并识别文字" }
        if !session.translationAllowed { return "这一话还没提取人物与术语：点击打开「术语」面板去提取" }
        if !ModelSettings.localDraft {
            return (session.hasPolish ? "重新翻译：" : "") + "用 DeepSeek 结合整话上下文直接翻译对白（⇧⌘P，已设置跳过本地初译）；拟声词用 Gemini 的译文或结合上下文推测；你改过的译文不会被覆盖"
        }
        return (session.hasPolish ? "重新润色：" : "") + "用 DeepSeek 结合整话上下文审校初译（⇧⌘P）：意思对的原样保留，有问题的才改并写明原因；拟声词结合上下文补全，推测的会标「推测」；你改过的译文不会被覆盖"
    }

    private var glossaryHelp: String {
        guard let g = session.glossary?.glossary else { return "人物与术语：查看和修改这部作品的人名、术语、称呼（⇧⌘G）" }
        return "人物与术语：人物 \(g.characters.count) · 术语 \(g.terms.count) · 称呼 \(g.addresses.count)（⇧⌘G）；所有话共用"
    }

    private func message(for error: EngineError) -> String {
        if error.isConflict { return "区域已在别处被修改，已重新加载最新版本，请重做刚才的操作" }
        return error.localizedDescription
    }

    private func stageTitle(_ stage: String) -> String {
        switch stage {
        case "loadModel": "加载模型"
        case "detect": "检测"
        case "group": "整理区域"
        case "ocr": "识别文字"
        case "ocrModel": "启动高精度文字识别"
        case "sfxRead": "识读手写拟声词"
        case "patch": "画笔修补"
        case "glossary": "提取人物与术语"
        case "draft": "本地初译"
        case "think": "DeepSeek 思考中（思考模型约 1 分钟后开始出结果）"
        case "polish": "DeepSeek 润色"
        case "clean": "去字"
        case "save": "保存"
        default: stage
        }
    }
}

private struct Banner: View {
    let text: String
    let symbol: String
    let tint: Color
    var dismiss: (() -> Void)?

    var body: some View {
        HStack {
            Image(systemName: symbol).foregroundStyle(tint)
            Text(text).lineLimit(2)
            Spacer()
            if let dismiss {
                Button("关闭", systemImage: "xmark", action: dismiss)
                    .labelStyle(.iconOnly)
                    .buttonStyle(.borderless)
                    .help("关闭这条提示")
            }
        }
        .font(.callout)
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(tint.opacity(0.12))
        .overlay(alignment: .bottom) { Divider() }
    }
}
