import AppKit
import SwiftUI

/// App settings (⌘,). The DeepSeek key lives in the Keychain and is handed to the engine at launch.
struct SettingsView: View {
    @Environment(AppModel.self) private var app
    @State private var key = ""
    @State private var hasKey = Keychain.read(Keychain.deepSeekAccount)?.isEmpty == false
    @State private var saved = false
    @State private var geminiKey = ""
    @State private var hasGeminiKey = !ModelSettings.geminiKey.isEmpty
    @AppStorage(ModelSettings.geminiModelKey) private var geminiModel = ModelSettings.defaultGeminiModel
    @AppStorage(TypesetFonts.dialogueKey) private var dialogueFont = TypesetFonts.defaultDialogue
    @AppStorage(TypesetFonts.sfxKey) private var sfxFont = TypesetFonts.defaultSfx
    @AppStorage(TypesetFonts.sfxSoftKey) private var sfxSoftFont = TypesetFonts.defaultSfxSoft
    @State private var otherFonts: [TypesetFonts.Choice] = []
    @AppStorage(LanguageDefaults.sourceKey) private var defaultSource = "ko"
    @AppStorage(LanguageDefaults.targetKey) private var defaultTarget = "zh-Hans"
    @State private var userFonts: [TypesetFonts.Choice] = []
    @State private var fontMessage: String?
    @AppStorage(ModelSettings.draftBackendKey) private var draftBackend = "local"
    @AppStorage(ModelSettings.draftHostKey) private var draftHost = ModelSettings.defaultDraftHost
    @AppStorage(ModelSettings.draftModelKey) private var draftModel = ModelSettings.defaultDraftModel
    @AppStorage(ModelSettings.polishBaseKey) private var polishBase = ModelSettings.defaultPolishBase
    @AppStorage(ModelSettings.polishModelKey) private var polishModel = ModelSettings.defaultPolishModel
    @AppStorage(ModelSettings.extractModelKey) private var extractModel = ModelSettings.defaultExtractModel
    @AppStorage(ModelSettings.generativeCleanKey) private var generativeClean = true
    @State private var draftModels: [String] = []
    @State private var polishModels: [String] = []
    @State private var draftStatus: String?
    @State private var polishStatus: String?
    /// The model environment the running engine was started with.
    @State private var appliedModels = ModelSettings.environment

    var body: some View {
        Form {
            Section {
                Picker("原文语言", selection: $defaultSource) {
                    ForEach(LanguageDefaults.sources, id: \.0) { code, name, supported in
                        Text(supported ? name : "\(name)（即将支持）").tag(code).selectionDisabled(!supported)
                    }
                }
                Picker("译文语言", selection: $defaultTarget) {
                    ForEach(LanguageDefaults.targets, id: \.0) { code, name in Text(name).tag(code) }
                }
            } header: {
                Text("新作品默认语言")
            } footer: {
                Text("第一次打开一部作品时使用；每部作品可以在「术语」面板顶部单独修改。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section {
                Picker("初译方式", selection: $draftBackend) {
                    Text("本地模型初译，DeepSeek 润色").tag("local")
                    Text("跳过初译，DeepSeek 直接翻译").tag("none")
                }
                .help("没有足够内存跑本地模型（约需 16GB 以上）时选「跳过初译」：对白由 DeepSeek 在润色时直接翻译，拟声词仍由 Gemini 看图翻译")
                if draftBackend != "none" {
                    LabeledContent("服务地址") {
                        TextField("", text: $draftHost, prompt: Text(ModelSettings.defaultDraftHost))
                            .help("本机 OpenAI 兼容服务（omlx）的地址和端口")
                    }
                    modelPicker("模型", selection: $draftModel, known: [], listed: draftModels)
                        .help("逐句初译用的本地翻译模型；Hy-MT2 系列效果最好")
                    HStack {
                        Button("检测连接并读取模型") { Task { await refreshDraftModels() } }
                        if let draftStatus { Text(draftStatus).font(.caption).foregroundStyle(.secondary) }
                    }
                }
            } header: {
                Text("初译")
            } footer: {
                Text(draftBackend == "none"
                    ? "跳过初译时，「初译」按钮只让 Gemini 翻译拟声词（没设 Gemini Key 时可以直接点「润色」）；对白在「润色」这一步由 DeepSeek 直接从原文翻译。"
                    : "本地模型约需 16GB 以上内存（Hy-MT2-7B 8bit 约 8GB）。机器跑不动时改选「跳过初译」。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section {
                SecureField("API Key", text: $key, prompt: Text(hasKey ? "已保存（输入新值可替换）" : "sk-…"))
                    .help("用于提取人物与术语、润色；保存在 macOS 钥匙串，不写入任何文件")
                HStack {
                    if hasKey {
                        Label("已保存在钥匙串", systemImage: "checkmark.seal.fill").foregroundStyle(.green)
                    } else {
                        Label("未设置", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                    }
                    Spacer()
                    if hasKey {
                        Button("删除", role: .destructive) { Task { await save("") } }
                            .help("从钥匙串删除这个 Key")
                    }
                    Button("保存 Key") { Task { await save(key.trimmingCharacters(in: .whitespacesAndNewlines)) } }
                        .disabled(key.trimmingCharacters(in: .whitespaces).isEmpty)
                        .help("保存到钥匙串并重启引擎使其生效")
                }
                LabeledContent("接口地址") {
                    TextField("", text: $polishBase, prompt: Text(ModelSettings.defaultPolishBase))
                        .help("DeepSeek 官方地址；也可以填其他 OpenAI 兼容服务的地址")
                }
                modelPicker("润色模型", selection: $polishModel, known: ModelSettings.knownPolishModels, listed: polishModels)
                    .help("润色用的模型。思考模型先理解整话再把生硬的初译改写成自然的中文；普通模型更快，改得更少")
                modelPicker("提取模型", selection: $extractModel, known: ModelSettings.knownExtractModels, listed: polishModels)
                    .help("提取人物与术语（也是翻译前的内容安全检查）用的模型")
                HStack {
                    Button("检测连接并读取模型") { Task { await refreshPolishModels() } }
                        .disabled(!hasKey)
                    if let polishStatus { Text(polishStatus).font(.caption).foregroundStyle(.secondary) }
                }
            } header: {
                Text("润色与提取（DeepSeek）")
            }
            Section {
                SecureField("API Key", text: $geminiKey, prompt: Text(hasGeminiKey ? "已保存（输入新值可替换）" : "AIza… / AQ.…"))
                    .help("初译时把每个拟声词的特写和周围画面发给 Gemini，由它认字并翻译；以明文保存在本 App 的设置里")
                HStack {
                    if hasGeminiKey {
                        Label("已保存（App 设置）", systemImage: "checkmark.seal.fill").foregroundStyle(.green)
                    } else {
                        Label("未设置：拟声词在润色时由 DeepSeek 推测", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                    }
                    Spacer()
                    if hasGeminiKey {
                        Button("删除", role: .destructive) { Task { await saveGemini("") } }
                    }
                    Button("保存 Key") { Task { await saveGemini(geminiKey.trimmingCharacters(in: .whitespacesAndNewlines)) } }
                        .disabled(geminiKey.trimmingCharacters(in: .whitespaces).isEmpty)
                        .help("保存到 App 设置并重启引擎使其生效")
                }
                LabeledContent("模型") {
                    TextField("", text: $geminiModel, prompt: Text(ModelSettings.defaultGeminiModel))
                        .help("默认 gemini-3.8-flash（每话约几美分）；可填 gemini-3.1-pro-preview 等")
                }
                Text("初译时，每个拟声词单独发一张原分辨率特写和周围画面，不画标记、不给识别结果，由 Gemini 先认字再翻译；润色只参考、不改动。Gemini 失败或未设置时，润色由 DeepSeek 推测。")
                    .font(.caption).foregroundStyle(.secondary)
            } header: {
                Text("拟声词（Gemini 看图）")
            }
            Section {
                Toggle("画面上的字用生成式模型重画", isOn: $generativeClean)
                    .help("拟声词、旁白等压在画面上的字：用 FLUX.2 Klein 4B（本机）把字下面的画重新画出来，发丝、液体、花纹更自然；每个字约 5–15 秒，一话多几分钟。效果不可靠时自动改用 LaMa。关闭后全部用 LaMa（快，但复杂画面会糊）")
                Text("白底气泡里的对白不受影响（直接填底色）。改动后点下方「应用并重启引擎」，再重新去字。")
                    .font(.caption).foregroundStyle(.secondary)
            } header: {
                Text("去字")
            }
            ComponentsSection()
            Section {
                HStack {
                    Text(modelsDirty ? "模型设置已修改，重启引擎后生效" : "当前引擎正在使用上面的设置")
                        .font(.caption).foregroundStyle(modelsDirty ? .orange : .secondary)
                    Spacer()
                    Button("应用并重启引擎") { Task { await applyModels() } }
                        .disabled(!modelsDirty)
                        .help("引擎启动时读取模型设置；正在进行的任务会中断")
                }
                if saved { Text("已保存，引擎已重启").font(.caption).foregroundStyle(.secondary) }
            }
            Section {
                Picker("方案", selection: presetBinding) {
                    ForEach(TypesetFonts.presets) { preset in
                        Text(preset.title).tag(preset.id)
                    }
                    Text("自定义").tag("custom")
                }
                .help("常用的字体搭配；选好后也可以再单独改对白或拟声词的字体")
                if let preset = TypesetFonts.presets.first(where: { $0.id == presetBinding.wrappedValue }) {
                    Text(preset.detail).font(.caption).foregroundStyle(.secondary)
                }
                fontPicker("对白 / 旁白", selection: $dialogueFont)
                    .help("气泡里的对白和画面上的旁白用的字体")
                fontPicker("动作拟声词", selection: $sfxFont)
                    .help("原图是彩色（红色等）的拟声词，如 磨蹭、舔舐：通常用粗毛笔或粗黑体")
                fontPicker("喘息拟声词", selection: $sfxSoftFont)
                    .help("原图是灰色、黑色的轻声拟声词，如 哈啊、嗯：通常用手写体")
                VStack(alignment: .center, spacing: 6) {
                    Text("美度啊，\n肉钱我给你\n放进去了。")
                        .font(.custom(dialogueFont, size: 20))
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 36).padding(.vertical, 16)
                        .foregroundStyle(.black)
                        .background(Ellipse().fill(.white))
                        .overlay(Ellipse().strokeBorder(.black.opacity(0.6)))
                    HStack(spacing: 24) {
                        Text("磨蹭")
                            .font(.custom(sfxFont, size: 30))
                            .foregroundStyle(Color(red: 0.62, green: 0.08, blue: 0.14))
                            .rotationEffect(.degrees(-12))
                        Text("哈啊…")
                            .font(.custom(sfxSoftFont, size: 24))
                            .foregroundStyle(.gray)
                            .rotationEffect(.degrees(10))
                    }
                }
                .frame(maxWidth: .infinity)
                HStack {
                    Button("添加字体文件…") { addFonts() }
                        .help("选择 .ttf / .otf / .ttc 字体文件（如思源黑体、站酷系列、霞鹜文楷），复制到本 App 里使用，不会装进系统")
                    Button("打开字体文件夹") {
                        try? FileManager.default.createDirectory(at: TypesetFonts.userFontsFolder, withIntermediateDirectories: true)
                        NSWorkspace.shared.open(TypesetFonts.userFontsFolder)
                    }
                    .help("已添加的字体放在这里；删掉文件后重启 App 即可移除")
                    Spacer()
                }
                if let fontMessage {
                    Text(fontMessage).font(.caption).foregroundStyle(.secondary)
                }
            } header: {
                Text("排字")
            } footer: {
                Text("编辑器「译图」和导出都用这里的字体，修改后立即生效。系统里装过的中文字体也会出现在列表里。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .onAppear { reloadFonts() }
        .formStyle(.grouped)
        .frame(width: 460)
        .padding(.vertical, 8)
    }

    private func fontPicker(_ title: String, selection: Binding<String>) -> some View {
        Picker(title, selection: selection) {
            if !userFonts.isEmpty {
                Section("已添加") { ForEach(userFonts) { Text($0.title).tag($0.id) } }
            }
            Section("推荐") { ForEach(TypesetFonts.curated) { Text($0.title).tag($0.id) } }
            if !otherFonts.isEmpty {
                Section("其他已安装字体") { ForEach(otherFonts) { Text($0.title).tag($0.id) } }
            }
        }
    }

    private var presetBinding: Binding<String> {
        Binding(
            get: {
                TypesetFonts.presets.first {
                    $0.fonts.dialogue == dialogueFont && $0.fonts.sfx == sfxFont && $0.fonts.sfxSoft == sfxSoftFont
                }?.id ?? "custom"
            },
            set: { id in
                guard let preset = TypesetFonts.presets.first(where: { $0.id == id }) else { return }
                dialogueFont = preset.fonts.dialogue
                sfxFont = preset.fonts.sfx
                sfxSoftFont = preset.fonts.sfxSoft
            }
        )
    }

    private func reloadFonts() {
        userFonts = TypesetFonts.userFonts()
        let known = Set(userFonts.map(\.id) + TypesetFonts.curated.map(\.id))
        otherFonts = TypesetFonts.others(excluding: known)
    }

    private func addFonts() {
        let panel = NSOpenPanel()
        panel.title = "添加字体"
        panel.allowedContentTypes = [.font]
        panel.allowsMultipleSelection = true
        guard panel.runModal() == .OK else { return }
        do {
            let added = try TypesetFonts.add(panel.urls)
            reloadFonts()
            fontMessage = added.isEmpty ? nil : "已添加：" + added.map(\.title).joined(separator: "、")
        } catch {
            fontMessage = error.localizedDescription
        }
    }

    /// Re-read on every render: the @AppStorage fields above trigger it when edited.
    private var modelsDirty: Bool {
        _ = (draftHost, draftModel, polishBase, polishModel, extractModel, generativeClean, geminiModel)
        return ModelSettings.environment != appliedModels
    }

    private func modelPicker(_ title: String, selection: Binding<String>, known: [(String, String)], listed: [String]) -> some View {
        let knownIDs = known.map(\.0)
        let extra = listed.filter { !knownIDs.contains($0) }
        let current = selection.wrappedValue
        return Picker(title, selection: selection) {
            ForEach(known, id: \.0) { Text($0.1).tag($0.0) }
            ForEach(extra, id: \.self) { Text($0).tag($0) }
            if !knownIDs.contains(current), !extra.contains(current) { Text(current).tag(current) }
        }
    }

    private func refreshDraftModels() async {
        guard let base = ModelSettings.draftBaseURL(draftHost) else { draftStatus = "地址格式不对"; return }
        draftStatus = "连接中…"
        do {
            draftModels = try await ModelSettings.listModels(base: base, key: nil)
            draftStatus = draftModels.isEmpty ? "已连接，但没有列出模型" : "已连接，\(draftModels.count) 个模型"
            if !draftModels.isEmpty, !draftModels.contains(draftModel) { draftStatus! += "；当前选择的模型不在列表里" }
        } catch {
            draftStatus = error.localizedDescription + "（确认 omlx 已启动）"
        }
    }

    private func refreshPolishModels() async {
        let trimmed = polishBase.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let base = URL(string: trimmed.isEmpty ? ModelSettings.defaultPolishBase : trimmed) else {
            polishStatus = "地址格式不对"; return
        }
        polishStatus = "连接中…"
        do {
            polishModels = try await ModelSettings.listModels(base: base, key: Keychain.read(Keychain.deepSeekAccount))
            polishStatus = "已连接，\(polishModels.count) 个模型"
        } catch {
            polishStatus = error.localizedDescription
        }
    }

    private func applyModels() async {
        await app.restartEngine()
        appliedModels = ModelSettings.environment
        saved = true
    }

    private func saveGemini(_ value: String) async {
        UserDefaults.standard.set(value, forKey: ModelSettings.geminiKeyKey)
        hasGeminiKey = !value.isEmpty
        geminiKey = ""
        await app.restartEngine()
        appliedModels = ModelSettings.environment
        saved = true
    }

    private func save(_ value: String) async {
        Keychain.write(Keychain.deepSeekAccount, value)
        hasKey = !value.isEmpty
        key = ""
        await app.restartEngine()
        appliedModels = ModelSettings.environment
        saved = true
    }
}
