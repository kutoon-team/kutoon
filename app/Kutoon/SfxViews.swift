import EngineKit
import SwiftUI

/// Inspector section for an SFX: what was read, the dictionary's renderings to pick from, and
/// quick manual entry. One SFX may have several renderings (하아 → 哈啊 / 呻吟……). Picking one
/// only fills the 译文（最终）box below; 保存 there puts it on the page (and in the dictionary).
struct SfxQuickEntry: View {
    let region: ReviewRegion
    @Bindable var session: ReviewSession
    @Bindable var draft: TranslationDraft

    @State private var ko: String
    @State private var newZh = ""
    @State private var query = ""
    @AppStorage("sfxRememberByDefault") private var remember = true
    @State private var showDictionary = false

    init(region: ReviewRegion, session: ReviewSession, draft: TranslationDraft) {
        self.region = region
        self.session = session
        self.draft = draft
        _ko = State(initialValue: region.sfxReading ?? region.sfxRead ?? "")
    }

    private var renderings: [SfxEntry] { session.sfxDictionary?.renderings(of: ko) ?? [] }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            readings

            // The SFX itself and its renderings.
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    TextField("韩文", text: $ko, prompt: Text("韩文拟声词"))
                        .labelsHidden()
                        .textFieldStyle(.roundedBorder)
                        .frame(maxWidth: 140)
                        .help("画面上写的韩文；改成别的词，下面就列出那个词的译法")

                }
                if renderings.isEmpty {
                    Text(ko.isEmpty ? "先填韩文，或在下面的词表里找" : "词表里还没有「\(ko)」，在下面填一个译法")
                        .font(.caption).foregroundStyle(.secondary)
                } else {
                    FlowLayout(spacing: 6) {
                        ForEach(renderings) { entry in
                            RenderingChip(entry: entry, selected: draft.isPicked(entry.zh)) {
                                fill(ko: entry.ko, zh: entry.zh)
                            }
                        }
                    }
                }
                HStack(spacing: 6) {
                    TextField("新译法", text: $newZh, prompt: Text(renderings.isEmpty ? "中文译法" : "另一个译法"))
                        .labelsHidden()
                        .textFieldStyle(.roundedBorder)
                        .onSubmit(fillNew)
                        .help("输入中文，回车填入下面的译文框")
                    Button("填入", action: fillNew)
                        .disabled(newZh.trimmingCharacters(in: .whitespaces).isEmpty)
                        .help("填入下面的「译文（最终）」，在那里点「保存」才会写到图上")
                }
                Toggle("保存时记入韩语拟声词表", isOn: $remember)
                    .toggleStyle(.checkbox)
                    .font(.callout)
                    .help("开启时，在下面点「保存」会把这个译法加进词表（同一个拟声词可以有多个译法）")
                Text("点选或填入只改下面的译文框，点「保存」后才会写到图上")
                    .font(.caption).foregroundStyle(.secondary)
            }

            Divider()

            // Find another SFX in the dictionary.
            VStack(alignment: .leading, spacing: 6) {
                TextField("搜索", text: $query, prompt: Text("在词表里找：韩文 / 中文 / 含义"))
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
                    .help("留空时按看图读出的韩文列出最接近的词；也可以输入中文找，比如「喘」「亲」")
                ForEach(session.sfxSuggestions(for: region, query: query), id: \.ko) { group in
                    if group.ko != ko || !query.isEmpty {
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Button(group.ko) { ko = group.ko }
                                .buttonStyle(.borderless)
                                .frame(width: 64, alignment: .leading)
                                .help("改用「\(group.ko)」并列出它的译法")
                            FlowLayout(spacing: 4) {
                                ForEach(group.renderings) { entry in
                                    RenderingChip(entry: entry, selected: false, compact: true) {
                                        ko = entry.ko
                                        fill(ko: entry.ko, zh: entry.zh)
                                    }
                                }
                            }
                        }
                    }
                }
            }

            Button("管理拟声词表…") { showDictionary = true }
                .buttonStyle(.link)
                .font(.caption)
        }
        .onChange(of: region.sfxReading) { _, new in if let new { ko = new } }
        .sheet(isPresented: $showDictionary) { SfxDictionaryView(session: session) }
    }

    @ViewBuilder
    private var readings: some View {
        VStack(alignment: .leading, spacing: 2) {
            if let read = region.sfxRead {
                if let raw = region.sfxReadRaw {
                    Text("看图读出：\(raw) → 按词表：\(read)").font(.callout)
                        .help("手写识别模型读出「\(raw)」，与词表里的「\(read)」只差一个字母，已按词表校正")
                } else {
                    Text("看图读出：\(read)").font(.callout)
                        .help("手写识别模型（ko-hand-ocr-vl）从画面上读出的韩文")
                }
            } else if region.sourceText == nil {
                Text("看图没有读出文字").font(.callout).foregroundStyle(.secondary)
            }
            if let reading = region.sfxReading, reading != region.sfxRead {
                Text("润色判断：\(reading)").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func fillNew() {
        let zh = newZh.trimmingCharacters(in: .whitespaces)
        guard !zh.isEmpty else { return }
        fill(ko: ko, zh: zh, fromDictionary: false)
        newZh = ""
    }

    /// Puts a rendering into the 译文（最终）box (in the work's script); nothing is saved yet.
    private func fill(ko: String, zh: String, fromDictionary: Bool = true) {
        let korean = ko.trimmingCharacters(in: .whitespaces).isEmpty ? nil : ko
        Task {
            let shown = await session.inTargetScript(zh)
            draft.fill(shown, from: fromDictionary ? zh : nil, ko: korean)
        }
    }
}

/// One rendering as a clickable chip.
private struct RenderingChip: View {
    let entry: SfxEntry
    let selected: Bool
    var compact = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 3) {
                Text(entry.zh).fontWeight(.semibold)
                if !compact, !entry.meaning.isEmpty {
                    Text(entry.meaning).foregroundStyle(.secondary)
                }
                if entry.origin == .user {
                    Image(systemName: "person.fill").font(.system(size: 8)).foregroundStyle(.secondary)
                }
            }
            .font(compact ? .callout : .body)
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(selected ? Color.accentColor.opacity(0.25) : Color.secondary.opacity(0.12),
                        in: Capsule())
            .overlay(Capsule().strokeBorder(selected ? Color.accentColor : .clear))
        }
        .buttonStyle(.plain)
        .help("用「\(entry.zh)」\(entry.meaning.isEmpty ? "" : "（\(entry.meaning)）")\(entry.origin == .user ? " · 你用过或添加的" : "")")
    }
}

/// The Korean SFX dictionary: each SFX with all its renderings; add, remove, search.
struct SfxDictionaryView: View {
    @Bindable var session: ReviewSession
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var onlyMine = false
    @State private var newKo = ""
    @State private var newZh = ""
    @State private var newMeaning = ""

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("韩语拟声词表").font(.title3.bold())
                    Text("所有韩漫共用；一个拟声词可以有多个译法，你用过的排在前面").font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button("完成") { dismiss() }.keyboardShortcut(.defaultAction)
            }
            .padding(14)
            Divider()
            HStack {
                TextField("搜索", text: $query, prompt: Text("搜索韩文 / 中文 / 含义"))
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
                Toggle("只看我的", isOn: $onlyMine).toggleStyle(.checkbox)
            }
            .padding(10)
            List {
                Section("添加") {
                    HStack {
                        TextField("韩文", text: $newKo, prompt: Text("韩文")).frame(width: 100)
                        TextField("中文", text: $newZh, prompt: Text("中文译法")).frame(width: 110)
                        TextField("含义", text: $newMeaning, prompt: Text("含义（可选）"))
                        Button("添加") {
                            let ops: [SfxOp] = [.upsert(ko: newKo, zh: newZh, meaning: newMeaning)]
                            Task { await session.editSfxDictionary(ops) }
                            newZh = ""; newMeaning = ""
                        }
                        .disabled(newKo.trimmingCharacters(in: .whitespaces).isEmpty
                            || newZh.trimmingCharacters(in: .whitespaces).isEmpty)
                        .help("给这个拟声词加一个译法（已有的译法保留）")
                    }
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
                }
                Section("拟声词 \(groups.count)") {
                    ForEach(groups, id: \.ko) { group in
                        SfxGroupRow(ko: group.ko, renderings: group.renderings, session: session) { newKo = group.ko }
                    }
                }
            }
        }
        .frame(minWidth: 600, minHeight: 540)
        .task { if session.sfxDictionary == nil { await session.loadSfxDictionary() } }
    }

    private var groups: [(ko: String, renderings: [SfxEntry])] {
        let q = query.trimmingCharacters(in: .whitespaces)
        return (session.sfxDictionary?.grouped ?? []).filter { g in
            (!onlyMine || g.renderings.contains { $0.origin == .user })
                && (q.isEmpty || g.ko.contains(q) || g.renderings.contains { $0.zh.contains(q) || $0.meaning.contains(q) })
        }
    }
}

private struct SfxGroupRow: View {
    let ko: String
    let renderings: [SfxEntry]
    let session: ReviewSession
    let addAnother: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(ko).font(.body.weight(.medium)).frame(width: 80, alignment: .leading)
            FlowLayout(spacing: 6) {
                ForEach(renderings) { entry in
                    HStack(spacing: 4) {
                        Text(entry.zh).fontWeight(.semibold)
                        if !entry.meaning.isEmpty { Text(entry.meaning).foregroundStyle(.secondary) }
                        Button {
                            Task { await session.editSfxDictionary([.delete(ko: entry.ko, zh: entry.zh)]) }
                        } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                            .buttonStyle(.borderless)
                            .help(entry.origin == .user ? "删除这个译法" : "隐藏这个内置译法（以后添加同样的译法会恢复）")
                    }
                    .font(.callout)
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(Color.secondary.opacity(entry.origin == .user ? 0.2 : 0.1), in: Capsule())
                }
            }
            Spacer(minLength: 0)
            Button("加译法", action: addAnother)
                .buttonStyle(.borderless)
                .font(.caption)
                .help("把「\(ko)」填进上面的添加栏，再输入一个新译法")
        }
    }
}

/// Wraps its children onto as many rows as needed.
struct FlowLayout: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, rowHeight: CGFloat = 0, maxX: CGFloat = 0
        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if x > 0, x + size.width > width {
                x = 0
                y += rowHeight + spacing
                rowHeight = 0
            }
            x += size.width + spacing
            maxX = max(maxX, x - spacing)
            rowHeight = max(rowHeight, size.height)
        }
        return CGSize(width: min(maxX, width), height: y + rowHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, rowHeight: CGFloat = 0
        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if x > bounds.minX, x + size.width > bounds.maxX {
                x = bounds.minX
                y += rowHeight + spacing
                rowHeight = 0
            }
            view.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
    }
}
