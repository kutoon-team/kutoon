import AppKit
import EngineKit
import SwiftUI

/// Shown when no text is selected in 译图: the work's lettering defaults for dialogue, SFX and
/// captions. Texts follow them unless adjusted one by one (their own values win).
struct GlobalTypesetPanel: View {
    @Bindable var session: ReviewSession
    let letterings: LetteringStore
    @State private var draft = TypesetDefaults()
    @State private var commit: Task<Void, Never>?

    var body: some View {
        Form {
            Section {
                Text("没有选中文本时，这里是本作品的排版默认值：所有没单独调过的文本都按这里排。选中某个文本，就只调那一个。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            category(.dialogue, title: "对白（气泡里）", showSize: true, autoStroke: "无")
            category(.sfx, title: "拟声词", showSize: false, autoStroke: "白边 10%")
            category(.caption, title: "旁白（画面上的字）", showSize: false, autoStroke: "反差色 8%")
            Section {
                Button("全部恢复自动") { set { $0 = TypesetDefaults() } }
                    .disabled(draft == TypesetDefaults())
            }
        }
        .formStyle(.grouped)
        .onAppear { draft = session.typesetDefaults }
        .onChange(of: session.typesetDefaults) { _, new in if commit == nil { draft = new } }
    }

    @ViewBuilder
    private func category(_ c: TypesetDefaults.Category, title: String, showSize: Bool, autoStroke: String) -> some View {
        let d = draft[c]
        Section(title) {
            if showSize {
                HStack {
                    Text("字号上限").frame(width: 64, alignment: .leading)
                    Slider(value: Binding(get: { (d.sizeRatio ?? 0.06) * 1000 }, set: { v in set(delay: true) { $0[c].sizeRatio = (v / 1000).rounded(to: 0.001) } }),
                           in: 20...120)
                    NumberBox(value: (d.sizeRatio ?? 0.06) * 1000, range: 10...200, digits: 0, unit: "‰") { v in set { $0[c].sizeRatio = v / 1000 } }
                    reset(d.sizeRatio != nil) { $0[c].sizeRatio = nil }
                }
                .help("对白最大字号 = 页宽 × 千分比（自动 60‰，1000 像素宽的图即 60）；气泡放不下会自动缩小")
            }
            HStack {
                Text("描边").frame(width: 64, alignment: .leading)
                Picker("描边", selection: Binding(get: { d.strokeColor ?? "" }, set: { v in set { $0[c].strokeColor = v.isEmpty ? nil : v } })) {
                    Text("自动（\(autoStroke)）").tag("")
                    Text("无").tag("none")
                    Text("白边").tag("#FFFFFF")
                    Text("黑边").tag("#141414")
                    if let custom = d.strokeColor, !["", "none", "#FFFFFF", "#141414"].contains(custom) { Text("自定").tag(custom) }
                }
                .labelsHidden()
                if let color = d.strokeColor, color != "none" {
                    ColorPicker("", selection: Binding(
                        get: { Color(cgColor: TypesetStyle.color(color) ?? CGColor(gray: 1, alpha: 1)) },
                        set: { v in set(delay: true) { $0[c].strokeColor = TypesetStyle.hex(NSColor(v).cgColor) } }
                    ), supportsOpacity: false).labelsHidden()
                }
            }
            HStack {
                Text("描边粗细").frame(width: 64, alignment: .leading)
                Slider(value: Binding(get: { (d.strokeWidth ?? (c == .sfx ? 0.1 : 0.08)) * 100 },
                                      set: { v in set(delay: true) { $0[c].strokeWidth = (v / 100).rounded(to: 0.01) } }), in: 0...30)
                NumberBox(value: (d.strokeWidth ?? (c == .sfx ? 0.1 : 0.08)) * 100, range: 0...50, digits: 0, unit: "%") { v in set { $0[c].strokeWidth = v / 100 } }
                reset(d.strokeWidth != nil) { $0[c].strokeWidth = nil }
            }
            .help("描边粗细，按字号的百分比（对白自动无描边时，这里的值在选了描边颜色后才起作用）")
            HStack {
                Text("行距").frame(width: 64, alignment: .leading)
                Slider(value: Binding(get: { d.lineSpacing ?? 1.22 }, set: { v in set(delay: true) { $0[c].lineSpacing = v.rounded(to: 0.01) } }), in: 0.8...2)
                NumberBox(value: d.lineSpacing ?? 1.22, range: 0.6...3, digits: 2, unit: "") { v in set { $0[c].lineSpacing = v } }
                reset(d.lineSpacing != nil) { $0[c].lineSpacing = nil }
            }
        }
    }

    private func reset(_ active: Bool, _ change: @escaping (inout TypesetDefaults) -> Void) -> some View {
        Button("自动") { set(change) }.buttonStyle(.borderless).font(.caption).disabled(!active)
    }

    private func set(delay: Bool = false, _ change: (inout TypesetDefaults) -> Void) {
        change(&draft)
        letterings.previewDefaults = draft  // the 译图 preview follows at once
        commit?.cancel()
        let value = draft
        commit = Task {
            if delay {
                try? await Task.sleep(for: .milliseconds(300))
                if Task.isCancelled { return }
            }
            await session.saveTypesetDefaults(value)
            commit = nil
        }
    }
}

private extension Double {
    func rounded(to step: Double) -> Double { (self / step).rounded() * step }
}

/// Number entry applied on Return or when the field loses focus.
struct NumberBox: View {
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
                .labelsHidden().textFieldStyle(.roundedBorder).multilineTextAlignment(.trailing).monospacedDigit()
                .frame(width: 50).focused($focused).onSubmit(commit)
                .onChange(of: focused) { _, f in if !f { commit() } }
            if !unit.isEmpty { Text(unit).foregroundStyle(.secondary) }
        }
        .onAppear { text = String(format: "%.\(digits)f", value) }
        .onChange(of: value) { _, v in if !focused { text = String(format: "%.\(digits)f", v) } }
    }

    private func commit() {
        guard let v = Double(text.trimmingCharacters(in: .whitespaces)) else { text = String(format: "%.\(digits)f", value); return }
        let clamped = min(max(v, range.lowerBound), range.upperBound)
        text = String(format: "%.\(digits)f", clamped)
        if abs(clamped - value) > 0.0001 { apply(clamped) }
    }
}
