import AppKit
import EngineKit
import SwiftUI

/// Inspector section "排版": manual lettering for the selected region, starting from what the 译图
/// preview actually drew. Every control has 自动 to go back; each change is one undoable edit.
/// Sliders and steppers apply after a short pause so dragging feels live without a flood of edits.
struct TypesetPanel: View {
    let region: ReviewRegion
    @Bindable var session: ReviewSession
    let letterings: LetteringStore
    let previewing: Bool

    @State private var draft: TypesetStyle
    @State private var commit: Task<Void, Never>?
    @State private var otherFonts: [TypesetFonts.Choice] = []

    init(region: ReviewRegion, session: ReviewSession, letterings: LetteringStore, previewing: Bool) {
        self.region = region
        self.session = session
        self.letterings = letterings
        self.previewing = previewing
        _draft = State(initialValue: region.typeset ?? TypesetStyle())
    }

    private var auto: SliceRenderer.Lettering? { letterings.byRegion[region.id] }
    /// An art style picked whose font must be downloaded first.
    @State private var pendingArt: ArtStyle?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !previewing {
                Label("切到「译图」可以直接在图上拖动、缩放、旋转文字", systemImage: "eye")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if Typesetter.isSfx(region) {
                artRow
                lookRow
            }
            fontRow
            if Typesetter.isSfx(region) {
                jitterRow
                directionRow
            }
            sizeRow
            colorRow
            opacityRow
            strokeRow
            rotationRow
            spacingRow
            linesRow
            offsetRow
            HStack {
                Text("译图里：拖文字移动 · 拖角缩放 · 拖圆点旋转 · 按住 ⌥ 拖识别框（重新自动排版）· 方向键微调 · [ ] 字号 · ⌘Z 撤销")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("全部自动") { set { $0 = TypesetStyle() } }
                    .disabled(draft.isEmpty)
                    .help("清除这个文本的所有手动排版，恢复自动排版")
            }
        }
        .onChange(of: region.typeset) { _, new in
            if commit == nil { draft = new ?? TypesetStyle() }
        }
        .onAppear { if otherFonts.isEmpty { otherFonts = TypesetFonts.userFonts() + TypesetFonts.curated } }
    }

    // MARK: Rows

    private var fontRow: some View {
        HStack {
            Text("字体").frame(width: 44, alignment: .leading)
            Picker("字体", selection: Binding(
                get: { draft.font ?? "" },
                set: { value in set { $0.font = value.isEmpty ? nil : value } }
            )) {
                Text("自动（\(fontTitle(auto?.fontName))）").tag("")
                Divider()
                ForEach(otherFonts) { Text($0.title).tag($0.id) }
                if let font = draft.font, !otherFonts.contains(where: { $0.id == font }) { Text(font).tag(font) }
            }
            .labelsHidden()
        }
    }

    private var sizeRow: some View {
        let current = draft.size ?? Double(auto?.fontSize ?? 40)
        return HStack {
            Text("字号").frame(width: 44, alignment: .leading)
            Slider(value: Binding(
                get: { current },
                set: { value in set(delay: true) { $0.size = value.rounded(); freezeLines(&$0) } }
            ), in: 8...240)
            NumberField(value: current, range: 4...600, digits: 0, unit: "") { v in set { $0.size = v; freezeLines(&$0) } }
                .help("直接输入字号，回车生效")
            Stepper("", value: Binding(get: { current }, set: { value in set(delay: true) { $0.size = value.rounded(); freezeLines(&$0) } }),
                    in: 4...600, step: 2)
                .labelsHidden()
            autoButton(draft.size != nil) { $0.size = nil; $0.lines = nil }
        }
        .help("字号（图片像素）。手动改字号后分行会固定，不再随框重新换行；自动时整话对白统一字号，气泡放不下才缩小")
    }

    private var colorRow: some View {
        HStack {
            Text("颜色").frame(width: 44, alignment: .leading)
            ColorPicker("颜色", selection: Binding(
                get: { Color(cgColor: TypesetStyle.color(draft.color ?? auto?.fill) ?? CGColor(gray: 0, alpha: 1)) },
                set: { color in set(delay: true) { $0.color = TypesetStyle.hex(NSColor(color).cgColor) } }
            ), supportsOpacity: false)
            .labelsHidden()
            Button("黑") { set { $0.color = "#141414" } }.buttonStyle(.borderless)
            Button("白") { set { $0.color = "#FFFFFF" } }.buttonStyle(.borderless)
            Spacer()
            autoButton(draft.color != nil) { $0.color = nil }
        }
    }

    /// A lettering look for this SFX (font + hand-drawn feel), from the curated art styles. A style
    /// whose font this Mac lacks is offered too: picking it asks to download the font.
    private var artRow: some View {
        let current = ArtStyle.catalog.first {
            $0.font == (draft.font ?? auto?.fontName) && abs($0.jitter - (draft.jitter ?? Double(auto?.jitter ?? 0))) < 0.01
        }
        return VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text("艺术字").frame(width: 44, alignment: .leading)
                Picker("艺术字", selection: Binding(
                    get: { draft.font == nil && draft.jitter == nil ? "" : current?.id ?? "custom" },
                    set: { id in
                        if id.isEmpty {
                            set { $0.font = nil; $0.jitter = nil }
                        } else if let art = ArtStyle.catalog.first(where: { $0.id == id }) {
                            if art.isAvailable { apply(art) } else { pendingArt = art }
                        }
                    }
                )) {
                    Text("自动（\(current?.title ?? fontTitle(auto?.fontName))）").tag("")
                    Divider()
                    ForEach(ArtStyle.catalog) { art in
                        if art.isAvailable {
                            Text(art.title).font(.custom(art.font, size: 14)).tag(art.id)
                        } else {
                            Text("\(art.title)（\(FontDownloader.importOnly[art.font] == nil ? "需下载" : "需导入字体")）").tag(art.id)
                        }
                    }
                    if current == nil, draft.font != nil || draft.jitter != nil { Text("自定").tag("custom") }
                }
                .labelsHidden()
                if !FontDownloader.shared.downloading.isEmpty { ProgressView().controlSize(.small) }
            }
            if let current { Text(current.detail).font(.caption).foregroundStyle(.secondary).padding(.leading, 52) }
        }
        .help("拟声词的艺术字风格：字体加手绘感一起换；也可以再单独改字体或手绘感")
        .alert("这套艺术字的字体还没有", isPresented: Binding(
            get: { pendingArt != nil }, set: { if !$0 { pendingArt = nil } }
        )) {
            if let art = pendingArt, FontDownloader.importOnly[art.font] != nil {
                Button("导入字体文件…") {
                    FontDownloader.shared.importFonts()
                    if art.isAvailable { apply(art) }
                }
            } else {
                Button("自动下载") {
                    guard let art = pendingArt else { return }
                    Task {
                        await FontDownloader.shared.download([art.font])
                        if art.isAvailable { apply(art) }
                    }
                }
            }
            Button("取消", role: .cancel) {}
        } message: {
            if let art = pendingArt {
                if FontDownloader.importOnly[art.font] != nil {
                    Text("「\(art.title)」要用 \(FontDownloader.title(art.font))。本软件不附带也不下载这款字体，请自行获取字体文件后导入。")
                } else {
                    Text("「\(art.title)」要用 \(FontDownloader.title(art.font))（\(FontDownloader.sizeNote([art.font]))）。是否自动下载？")
                }
            }
        }
    }

    private func apply(_ art: ArtStyle) {
        set { style in
            style.font = art.font
            style.jitter = art.jitter
        }
    }

    /// Gemini's reading of the original lettering (arrangement, closest style), asked again.
    private var lookRow: some View {
        HStack(spacing: 8) {
            Text(lookSummary).font(.caption).foregroundStyle(.secondary)
            Spacer()
            Button("让 Gemini 看原字") { Task { await session.askSfxLook([region.id]) } }
                .help("让 Gemini 重新看这个拟声词的原字：怎么排（横排/竖排/斜排）、哪套艺术字最像；不改译文")
            Button("整话补问") { Task { await session.askSfxLook() } }
                .help("本话所有还不知道排列和参考字体的拟声词，一起问 Gemini（不改译文）")
        }
        .disabled(session.isDetecting)
        .buttonStyle(.borderless)
    }

    private var lookSummary: String {
        let style = ArtStyle.catalog.first { $0.id == region.sfxStyle }?.title
        switch (region.sfxDirection, style) {
        case (nil, nil): return "Gemini 还没看过原字"
        default:
            let direction = ["horizontal": "横排", "vertical": "竖排", "rotated": "斜排"][region.sfxDirection ?? ""] ?? "排列未知"
            return "Gemini：\(direction) · 参考字体 \(style ?? "未知")"
        }
    }

    /// How hand-drawn the characters look: each one turned, scaled and nudged a little.
    private var jitterRow: some View {
        let value = draft.jitter ?? Double(auto?.jitter ?? 0)
        return HStack {
            Text("手绘感").frame(width: 44, alignment: .leading)
            Slider(value: Binding(get: { value }, set: { v in set(delay: true) { $0.jitter = (v * 100).rounded() / 100 } }),
                   in: 0...1)
            NumberField(value: value * 100, range: 0...100, digits: 0, unit: "%") { v in set { $0.jitter = v / 100 } }
            autoButton(draft.jitter != nil) { $0.jitter = nil }
        }
        .help("每个字随机转一点、大小变一点、错开一点，像手写；0% 为字体原样")
    }

    /// SFX arrangement: level, upright characters stacked downwards, or the whole line turned
    /// along the original's slant. "自动" follows what Gemini saw when it translated the SFX.
    private var directionRow: some View {
        HStack {
            Text("排列").frame(width: 44, alignment: .leading)
            Picker("排列", selection: Binding(
                get: { draft.direction ?? "" },
                set: { value in set { $0.direction = value.isEmpty ? nil : value; $0.rotation = nil } }
            )) {
                Text(autoDirectionLabel).tag("")
                Text("横排").tag("horizontal")
                Text("竖排（字正立）").tag("vertical")
                Text("沿原文方向").tag("rotated")
            }
            .labelsHidden()
            .frame(width: 160)
            Spacer()
        }
        .help("拟声词怎么排：横排；竖排时每个字正立往下叠；沿原文方向时整行跟着原字的角度转")
    }

    private var autoDirectionLabel: String {
        switch region.sfxDirection {
        case "horizontal": "自动（横排）"
        case "vertical": "自动（竖排）"
        case "rotated": "自动（沿原文方向）"
        default: "自动"
        }
    }

    /// Translucent lettering (a grey face over the art, like the original): how much shows through.
    private var opacityRow: some View {
        let value = draft.opacity ?? Double(auto?.opacity ?? 1)
        return HStack {
            Text("不透明").frame(width: 44, alignment: .leading)
            Slider(value: Binding(get: { value }, set: { v in set(delay: true) { $0.opacity = (v * 100).rounded() / 100 } }),
                   in: 0.05...1)
            NumberField(value: value * 100, range: 5...100, digits: 0, unit: "%") { v in set { $0.opacity = v / 100 } }
            autoButton(draft.opacity != nil) { $0.opacity = nil }
        }
        .help("字的填色有多不透明：原图是半透明字时自动测出，100% 为实心")
    }

    private var strokeRow: some View {
        let hasStroke = draft.strokeColor.map { $0 != "none" } ?? (auto?.stroke != nil)
        let width = draft.strokeWidth ?? Double(auto?.strokeRatio ?? 0)
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("描边").frame(width: 44, alignment: .leading)
                Picker("描边", selection: Binding(
                    get: { draft.strokeColor ?? "" },
                    set: { value in set { $0.strokeColor = value.isEmpty ? nil : value } }
                )) {
                    Text("自动").tag("")
                    Text("无").tag("none")
                    Text("白边").tag("#FFFFFF")
                    Text("黑边").tag("#141414")
                    if let c = draft.strokeColor, !["", "none", "#FFFFFF", "#141414"].contains(c) { Text("自定").tag(c) }
                }
                .labelsHidden()
                .frame(width: 90)
                if hasStroke {
                    ColorPicker("描边颜色", selection: Binding(
                        get: {
                            Color(cgColor: TypesetStyle.color(draft.strokeColor ?? auto?.stroke) ?? CGColor(gray: 1, alpha: 1))
                        },
                        set: { color in set(delay: true) { $0.strokeColor = TypesetStyle.hex(NSColor(color).cgColor) } }
                    ), supportsOpacity: false)
                    .labelsHidden()
                }
                Spacer()
            }
            if hasStroke {
                HStack {
                    Text("粗细").frame(width: 44, alignment: .leading).foregroundStyle(.secondary)
                    Slider(value: Binding(get: { width }, set: { v in set(delay: true) { $0.strokeWidth = (v * 100).rounded() / 100 } }),
                           in: 0...0.3)
                    NumberField(value: width * 100, range: 0...50, digits: 0, unit: "%") { v in set { $0.strokeWidth = v / 100 } }
                    autoButton(draft.strokeWidth != nil) { $0.strokeWidth = nil }
                }
                .help("描边粗细，按字号的百分比")
            }
        }
    }

    private var rotationRow: some View {
        let degrees = draft.rotation ?? Double(auto?.rotationDegrees ?? 0)
        return HStack {
            Text("旋转").frame(width: 44, alignment: .leading)
            Slider(value: Binding(get: { degrees }, set: { v in set(delay: true) { $0.rotation = v.rounded() } }), in: -60...60)
            NumberField(value: degrees, range: -180...180, digits: 0, unit: "°") { v in set { $0.rotation = v } }
            autoButton(draft.rotation != nil) { $0.rotation = nil }
        }
        .help("顺时针为正。拟声词自动跟随原字角度")
    }

    private var spacingRow: some View {
        let spacing = draft.lineSpacing ?? Double(auto?.lineSpacing ?? 1.22)
        return HStack {
            Text("行距").frame(width: 44, alignment: .leading)
            Slider(value: Binding(get: { spacing }, set: { v in set(delay: true) { $0.lineSpacing = (v * 100).rounded() / 100 } }),
                   in: 0.8...2)
            NumberField(value: spacing, range: 0.6...3, digits: 2, unit: "") { v in set { $0.lineSpacing = v } }
            autoButton(draft.lineSpacing != nil) { $0.lineSpacing = nil }
        }
        .help("行高 = 字号 × 行距。分行请直接在译文里换行")
    }

    @ViewBuilder
    private var linesRow: some View {
        if let lines = draft.lines {
            HStack {
                Text("分行").frame(width: 44, alignment: .leading)
                Text("已固定 \(lines.count) 行").foregroundStyle(.secondary)
                Spacer()
                autoButton(true) { $0.lines = nil }
            }
            .help("手动缩放或改字号后，文字按当时的分行固定，不会随识别框或字号重新换行；点「自动」恢复自动换行。改了译文内容后固定分行自动失效")
        }
    }

    /// Hand-set size keeps the lines as they are drawn now (no re-wrap).
    private func freezeLines(_ style: inout TypesetStyle) {
        if style.lines == nil, let lines = auto?.lines, !lines.isEmpty { style.lines = lines }
    }

    private var offsetRow: some View {
        HStack {
            Text("位置").frame(width: 44, alignment: .leading)
            Text("→ \(Int(draft.offsetX ?? 0))  ↓ \(Int(draft.offsetY ?? 0))").monospacedDigit().foregroundStyle(.secondary)
            Spacer()
            autoButton(draft.offsetX != nil || draft.offsetY != nil) { $0.offsetX = nil; $0.offsetY = nil }
        }
        .help("在译图里选中后用方向键移动文字（不动区域框）")
    }

    private func autoButton(_ active: Bool, reset: @escaping (inout TypesetStyle) -> Void) -> some View {
        Button("自动") { set(reset) }
            .buttonStyle(.borderless)
            .font(.caption)
            .disabled(!active)
            .help("恢复这一项的自动值")
    }

    private func fontTitle(_ name: String?) -> String {
        guard let name else { return "—" }
        return (otherFonts.first { $0.id == name }?.title) ?? name
    }

    // MARK: Commit

    /// Updates the draft and saves it — at once, or after a short pause while dragging.
    private func set(delay: Bool = false, _ change: (inout TypesetStyle) -> Void) {
        change(&draft)
        letterings.preview[region.id] = draft  // the 译图 preview follows at once; saved after the pause
        commit?.cancel()
        let style = draft, id = region.id
        commit = Task {
            if delay {
                try? await Task.sleep(for: .milliseconds(250))
                if Task.isCancelled { return }
            }
            await session.setTypeset(id, style)
            commit = nil
        }
    }
}

/// A small number box: type a value and press Return (or leave the field) to apply it.
/// Follows the value from outside (slider, keys) while not being edited.
private struct NumberField: View {
    let value: Double
    let range: ClosedRange<Double>
    let digits: Int
    let unit: String
    let apply: (Double) -> Void
    @State private var text = ""
    @FocusState private var focused: Bool

    var body: some View {
        HStack(spacing: 1) {
            TextField("", text: $text)
                .labelsHidden()
                .textFieldStyle(.roundedBorder)
                .multilineTextAlignment(.trailing)
                .monospacedDigit()
                .frame(width: digits > 0 ? 52 : 46)
                .focused($focused)
                .onSubmit(commit)
                .onChange(of: focused) { _, isFocused in if !isFocused { commit() } }
            if !unit.isEmpty { Text(unit).foregroundStyle(.secondary) }
        }
        .onAppear { text = formatted(value) }
        .onChange(of: value) { _, new in if !focused { text = formatted(new) } }
    }

    private func formatted(_ v: Double) -> String { String(format: "%.\(digits)f", v) }

    private func commit() {
        let cleaned = text.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: unit, with: "")
        guard let v = Double(cleaned) else { text = formatted(value); return }
        let clamped = min(max(v, range.lowerBound), range.upperBound)
        text = formatted(clamped)
        if abs(clamped - value) > 0.0001 { apply(clamped) }
    }
}
