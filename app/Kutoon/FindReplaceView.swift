import EngineKit
import SwiftUI

/// ⌘F: find and replace in this chapter's translations, drafts or source text, plus the work's
/// replacement rules (applied automatically after every polish).
struct FindReplaceView: View {
    @Bindable var session: ReviewSession
    @Environment(\.dismiss) private var dismiss

    enum Tab: String, CaseIterable, Identifiable {
        case find, rules
        var id: String { rawValue }
        var title: String { self == .find ? "查找替换" : "替换规则" }
    }

    @State private var tab: Tab = .find
    @AppStorage("findText") private var find = ""
    @AppStorage("replaceText") private var replacement = ""
    @AppStorage("findRegex") private var regex = false
    @State private var field: TextKind = .translation
    @State private var message: String?
    @State private var addSeed = false

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Picker("", selection: $tab) {
                    ForEach(Tab.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .fixedSize()
                Spacer()
                Button("完成") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            .padding(12)
            Divider()
            switch tab {
            case .find: findPane
            case .rules: RulesPane(session: session, seed: (find, replacement, regex), addSeed: $addSeed)
            }
        }
        .frame(minWidth: 620, minHeight: 520)
        .task { if session.rules == nil { await session.loadRules() } }
    }

    // MARK: Find / replace

    private var replacer: TextReplacer? { TextReplacer(find: find, replace: replacement, regex: regex) }

    private var findPane: some View {
        let hits = replacer.map { session.matches(field, $0) } ?? []
        let numbers = session.numbers
        return VStack(alignment: .leading, spacing: 8) {
            Grid(alignment: .leading, horizontalSpacing: 8, verticalSpacing: 8) {
                GridRow {
                    Text("查找")
                    TextField("查找", text: $find, prompt: Text("要找的文字"))
                        .labelsHidden().textFieldStyle(.roundedBorder)
                }
                GridRow {
                    Text("替换为")
                    TextField("替换为", text: $replacement, prompt: Text(regex ? "可用 $1 引用分组" : "替换成的文字（留空 = 删除）"))
                        .labelsHidden().textFieldStyle(.roundedBorder)
                }
                GridRow {
                    Text("范围")
                    HStack {
                        Picker("范围", selection: $field) {
                            ForEach(TextKind.allCases) { Text($0.title).tag($0) }
                        }
                        .labelsHidden()
                        .pickerStyle(.segmented)
                        .fixedSize()
                        Toggle("正则表达式", isOn: $regex).toggleStyle(.checkbox)
                        Spacer()
                    }
                }
            }
            HStack {
                if !find.isEmpty, replacer == nil {
                    Label("正则表达式有误", systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                } else {
                    Text(find.isEmpty ? "输入要找的文字" : "找到 \(hits.count) 处").foregroundStyle(.secondary)
                }
                if let message { Text(message).foregroundStyle(.secondary) }
                Spacer()
                Button("加为替换规则") {
                    addSeed = true
                    tab = .rules
                }
                .disabled(find.isEmpty || field != .translation)
                .help("以后每次润色完，自动对译文做这个替换（按作品保存）")
                Button("全部替换") {
                    guard let replacer else { return }
                    Task {
                        let n = await session.replace(field, replacer)
                        message = "已替换 \(n) 处（⌘Z 可撤销）"
                    }
                }
                .disabled(hits.isEmpty)
                .keyboardShortcut(.return, modifiers: .command)
                .help("一次替换全部 \(hits.count) 处，算一次修改（⌘↩）")
            }
            List(hits) { region in
                HStack(alignment: .top, spacing: 8) {
                    Text("#\(numbers[region.id] ?? 0)").monospacedDigit().foregroundStyle(.secondary).frame(width: 40, alignment: .leading)
                    if let text = field.value(of: region), let replacer {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(highlighted(text, replacer))
                            if !replacement.isEmpty || !find.isEmpty {
                                Text(replacer.apply(text)).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                    Spacer()
                    Button("定位") { session.selection = region.id }
                        .buttonStyle(.borderless)
                        .help("在编辑器里选中这个区域")
                    Button("替换") {
                        guard let replacer else { return }
                        Task { await session.replace(field, replacer, in: [region.id]) }
                    }
                    .buttonStyle(.borderless)
                }
            }
            .listStyle(.inset)
        }
        .padding(12)
    }

    private func highlighted(_ text: String, _ replacer: TextReplacer) -> AttributedString {
        var out = AttributedString(text)
        for range in replacer.ranges(in: text) {
            guard let lower = AttributedString.Index(range.lowerBound, within: out),
                  let upper = AttributedString.Index(range.upperBound, within: out) else { continue }
            out[lower..<upper].backgroundColor = .yellow.opacity(0.45)
            out[lower..<upper].foregroundColor = .black
        }
        return out
    }
}

/// The work's replacement rules: edited locally, saved as a whole.
private struct RulesPane: View {
    @Bindable var session: ReviewSession
    let seed: (find: String, replace: String, regex: Bool)
    @Binding var addSeed: Bool

    /// A row being edited (stable identity even while its text changes).
    struct Row: Identifiable, Equatable {
        let id = UUID()
        var rule: ReplaceRule
    }

    @State private var rows: [Row] = []
    private var rules: [ReplaceRule] { rows.map(\.rule) }
    @State private var loaded = false
    @State private var message: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("按作品保存，所有章节共用。每次润色完自动按顺序替换译文；人工改过的译文不受影响。")
                .font(.caption).foregroundStyle(.secondary)
            List {
                ForEach($rows) { $row in
                    HStack {
                        Toggle("", isOn: $row.rule.enabled).labelsHidden().help("启用这条规则")
                        TextField("查找", text: $row.rule.find, prompt: Text("查找")).labelsHidden().textFieldStyle(.roundedBorder)
                        Image(systemName: "arrow.right").foregroundStyle(.secondary)
                        TextField("替换为", text: $row.rule.replace, prompt: Text("替换为")).labelsHidden().textFieldStyle(.roundedBorder)
                        Toggle("正则", isOn: $row.rule.regex).toggleStyle(.checkbox)
                        Button(role: .destructive) { rows.removeAll { $0.id == row.id } } label: { Image(systemName: "trash") }
                            .buttonStyle(.borderless)
                            .help("删除这条规则（保存后生效）")
                    }
                }
                .onMove { rows.move(fromOffsets: $0, toOffset: $1) }
            }
            .listStyle(.inset)
            HStack {
                Button("新增规则", systemImage: "plus") {
                    rows.append(Row(rule: ReplaceRule(find: "", replace: "")))
                }
                if let message { Text(message).foregroundStyle(.secondary) }
                Spacer()
                Button("套用到本话") {
                    Task {
                        await save()
                        let n = await session.applyRulesToChapter()
                        message = n == 0 ? "本话没有需要替换的" : "已替换 \(n) 处（⌘Z 可撤销）"
                    }
                }
                .help("现在就对这一话的译文按规则替换一遍（包括人工改过的）")
                Button("保存") { Task { await save() } }
                    .disabled(!changed)
                    .keyboardShortcut("s", modifiers: .command)
            }
        }
        .padding(12)
        .onAppear {
            load()
            if addSeed, !seed.find.isEmpty {
                rows.append(Row(rule: ReplaceRule(find: seed.find, replace: seed.replace, regex: seed.regex)))
                addSeed = false
            }
        }
        .onChange(of: session.rules) { _, _ in if !changed { load(force: true) } }
    }

    private var invalid: Bool {
        rules.contains { $0.find.isEmpty || TextReplacer(find: $0.find, replace: $0.replace, regex: $0.regex) == nil }
    }

    private var changed: Bool { rules != (session.rules?.rules ?? []) }

    private func load(force: Bool = false) {
        guard !loaded || force else { return }
        rows = (session.rules?.rules ?? []).map { Row(rule: $0) }
        loaded = session.rules != nil
    }

    private func save() async {
        guard changed else { return }
        guard !invalid else { message = "有规则的「查找」为空或正则有误"; return }
        await session.saveRules(rules)
        message = "已保存"
    }
}
