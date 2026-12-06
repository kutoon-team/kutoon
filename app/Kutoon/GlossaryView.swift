import EngineKit
import SwiftUI

/// Characters, terms and forms of address of the series, with DeepSeek extraction for this chapter.
/// Every edit is saved at once and locks the entry (extraction never changes it again).
struct GlossaryView: View {
    @Bindable var session: ReviewSession
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            if let error = session.lastError {
                Label(error.localizedDescription, systemImage: "xmark.octagon")
                    .foregroundStyle(.red).font(.callout)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 14).padding(.vertical, 6)
                    .background(.red.opacity(0.08))
            }
            if let renamed, renamedHits > 0 {
                HStack {
                    Label("本话译文里还有 \(renamedHits) 处「\(renamed.old)」", systemImage: "character.cursor.ibeam")
                    Spacer()
                    Button("全部改成「\(renamed.new)」") {
                        let r = renamed
                        Task { _ = await session.replace(.translation, TextReplacer(find: r.old, replace: r.new, regex: false)!) }
                        self.renamed = nil
                    }
                    .help("一次替换本话所有译文里的旧名（可 ⌘Z 撤销）。其他话重新润色时会用新名字")
                    Button("不用") { self.renamed = nil }
                }
                .font(.callout)
                .padding(.horizontal, 14).padding(.vertical, 6)
                .background(.blue.opacity(0.08))
            }
            if let state = session.glossary {
                List {
                    WorkLanguageSection(session: session)
                    if let check = state.check, check.minorHit { minorWarning(check) }
                    if state.check == nil { notExtractedHint }
                    charactersSection(state.glossary)
                    termsSection(state.glossary)
                    addressesSection(state.glossary)
                }
                .listStyle(.inset)
            } else {
                ProgressView("正在读取术语表…").frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .frame(minWidth: 760, minHeight: 520)
        .task { await session.loadGlossary() }
    }

    // MARK: Header

    private var header: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("作品设置与人物术语").font(.title3.bold())
                Text(seriesName).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if let job = session.job, !job.state.isFinished, job.kind == "glossary" {
                ProgressView().controlSize(.small)
                Text("DeepSeek 抽取中…").foregroundStyle(.secondary)
            }
            Button(extracted ? "重新从本话提取" : "从本话提取", systemImage: "person.text.rectangle") {
                Task { await session.extractGlossary() }
            }
            .disabled(!session.hasText || session.isDetecting)
            .help(session.hasText
                ? "用 DeepSeek 从本话原文抽取人名、性别、称呼和专有名词；已知和你改过的条目不会被改动"
                : "先识别文字，才能提取人物与术语")
            Button("完成") { dismiss() }
                .keyboardShortcut(.defaultAction)
        }
        .padding(14)
    }

    private var seriesName: String {
        guard let root = session.glossary?.seriesRoot else { return "" }
        return "作品：" + URL(filePath: root).lastPathComponent + " · 所有话共用"
    }

    private var extracted: Bool { session.glossary?.check != nil }

    private var notExtractedHint: some View {
        Section {
            Label {
                Text("这一话还没提取人物与术语。提取同时是翻译前的内容安全检查，完成后才能初译和润色——点右上角「从本话提取」。")
            } icon: {
                Image(systemName: "info.circle.fill").foregroundStyle(.blue)
            }
        }
    }

    private func minorWarning(_ check: ChapterCheck) -> some View {
        Section {
            Label {
                VStack(alignment: .leading, spacing: 4) {
                    Text("这一话命中未成年人内容检查，不会进行翻译。").bold()
                    if !check.minorWho.isEmpty { Text("涉及：\(check.minorWho)") }
                    if !check.minorEvidence.isEmpty { Text("依据：\(check.minorEvidence)").font(.caption) }
                }
            } icon: {
                Image(systemName: "hand.raised.fill").foregroundStyle(.red)
            }
        }
    }

    /// A character's Chinese name just changed (old → new): offer to fix this chapter's translations.
    @State private var renamed: (old: String, new: String)?

    private var renamedHits: Int {
        guard let renamed, let replacer = TextReplacer(find: renamed.old, replace: renamed.new, regex: false) else { return 0 }
        return session.matches(.translation, replacer).count
    }

    private func save(_ op: GlossaryOp) {
        if case .upsertCharacter(let c) = op,
           let old = session.glossary?.glossary.characters.first(where: { $0.id == c.id })?.zh,
           !old.isEmpty, old != c.zh {
            renamed = (old, c.zh)
        }
        Task { await session.editGlossary([op]) }
    }

    private func charactersSection(_ g: Glossary) -> some View {
        CharactersSection(characters: g.characters, chapterKey: session.glossary?.chapterKey ?? "", save: save)
    }

    private func termsSection(_ g: Glossary) -> some View {
        TermsSection(terms: g.terms, chapterKey: session.glossary?.chapterKey ?? "", save: save)
    }

    private func addressesSection(_ g: Glossary) -> some View {
        AddressesSection(glossary: g, save: save)
    }

}

private func shortID() -> String {
    String(UUID().uuidString.lowercased().replacingOccurrences(of: "-", with: "").prefix(10))
}

private struct CharactersSection: View {
    let characters: [GlossaryCharacter]
    let chapterKey: String
    let save: (GlossaryOp) -> Void

    var body: some View {
        Section(header: Text("人物 \(characters.count)")) {
            if characters.isEmpty {
                Text("还没有人物。点「从本话提取」，或在下面手动添加。").foregroundStyle(.secondary)
            }
            ForEach(characters) { c in
                CharacterRow(
                    character: c,
                    onSave: { save(.upsertCharacter($0)) },
                    onDelete: { save(.delete(kind: "character", id: c.id)) }
                )
            }
            AddRow(koPrompt: "韩文名", zhPrompt: "中文名", onAdd: { ko, zh in
                save(.upsertCharacter(GlossaryCharacter(
                    id: "c-" + shortID(), ko: ko, zh: zh, gender: .unknown, role: "", aliases: [],
                    firstChapter: chapterKey, locked: true
                )))
            })
        }
    }
}

private struct TermsSection: View {
    let terms: [GlossaryTerm]
    let chapterKey: String
    let save: (GlossaryOp) -> Void

    var body: some View {
        Section(header: Text("术语 \(terms.count)")) {
            ForEach(terms) { t in
                TermRow(
                    term: t,
                    onSave: { save(.upsertTerm($0)) },
                    onDelete: { save(.delete(kind: "term", id: t.id)) }
                )
            }
            AddRow(koPrompt: "韩文", zhPrompt: "中文译名", onAdd: { ko, zh in
                save(.upsertTerm(GlossaryTerm(
                    id: "t-" + shortID(), ko: ko, zh: zh, type: .other, firstChapter: chapterKey, locked: true
                )))
            })
        }
    }
}

private struct AddressesSection: View {
    let glossary: Glossary
    let save: (GlossaryOp) -> Void

    var body: some View {
        let names = Dictionary(uniqueKeysWithValues: glossary.characters.map { ($0.id, $0.zh) })
        Section(header: Text("称呼 \(glossary.addresses.count)（谁当面怎么叫谁）")) {
            if glossary.addresses.isEmpty {
                Text("还没有称呼。称呼由提取自动生成，例如「美度 → 老板：사장님 = 老板」。").foregroundStyle(.secondary)
            }
            ForEach(glossary.addresses) { a in
                AddressRow(
                    address: a,
                    from: names[a.fromId] ?? "?",
                    to: names[a.toId] ?? "?",
                    onSave: { save(.upsertAddress($0)) },
                    onDelete: { save(.delete(kind: "address", id: a.id)) }
                )
            }
        }
    }
}

// MARK: - Rows

private struct CharacterRow: View {
    let character: GlossaryCharacter
    let onSave: (GlossaryCharacter) -> Void
    let onDelete: () -> Void
    @State private var draft: GlossaryCharacter
    @FocusState private var editing: Bool

    init(character: GlossaryCharacter, onSave: @escaping (GlossaryCharacter) -> Void, onDelete: @escaping () -> Void) {
        self.character = character
        self.onSave = onSave
        self.onDelete = onDelete
        _draft = State(initialValue: character)
    }

    var body: some View {
        HStack(spacing: 10) {
            Text(character.ko).frame(width: 90, alignment: .leading).textSelection(.enabled)
                .help("漫画里的韩文名")
            Image(systemName: "arrow.right").foregroundStyle(.tertiary)
            TextField("中文名", text: $draft.zh)
                .frame(width: 110)
                .focused($editing)
                .onSubmit { commit() }
                .help("所有话统一使用的中文名；改完离开输入框或回车即保存")
            Picker("性别", selection: $draft.gender) {
                Text("男").tag(Gender.m)
                Text("女").tag(Gender.f)
                Text("未知").tag(Gender.unknown)
            }
            .labelsHidden()
            .frame(width: 70)
            .onChange(of: draft.gender) { _, _ in commit() }
            .help("性别会告诉翻译模型，影响称呼和代词")
            TextField("身份", text: $draft.role)
                .focused($editing)
                .onSubmit { commit() }
                .help("一句话身份和关系（如「多率的前男友兼现任上司」），作为翻译背景；离开输入框或回车即保存")
            if !character.aliases.isEmpty {
                Text(character.aliases.map { "\($0.ko)=\($0.zh)" }.joined(separator: "，"))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    .help("别名：" + character.aliases.map { "\($0.ko) → \($0.zh)" }.joined(separator: "，"))
            }
            LockBadge(locked: character.locked)
            DeleteButton(what: "人物", action: onDelete)
        }
        .onChange(of: character) { _, new in if !editing { draft = new } }
        // Leaving a field (click elsewhere, Tab, closing the panel) saves too, not only Return.
        .onChange(of: editing) { _, now in if !now { commit() } }
        .onDisappear { commit() }
    }

    private func commit() {
        guard draft != character, !draft.zh.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        onSave(draft)
    }
}

private struct TermRow: View {
    let term: GlossaryTerm
    let onSave: (GlossaryTerm) -> Void
    let onDelete: () -> Void
    @State private var draft: GlossaryTerm
    @FocusState private var editing: Bool

    init(term: GlossaryTerm, onSave: @escaping (GlossaryTerm) -> Void, onDelete: @escaping () -> Void) {
        self.term = term
        self.onSave = onSave
        self.onDelete = onDelete
        _draft = State(initialValue: term)
    }

    var body: some View {
        HStack(spacing: 10) {
            Text(term.ko).frame(width: 90, alignment: .leading).textSelection(.enabled)
            Image(systemName: "arrow.right").foregroundStyle(.tertiary)
            TextField("中文译名", text: $draft.zh)
                .frame(width: 160)
                .focused($editing)
                .onSubmit { commit() }
                .help("统一使用的中文译名；离开输入框或回车即保存")
            Picker("类型", selection: $draft.type) {
                Text("地点").tag(TermType.place)
                Text("组织").tag(TermType.org)
                Text("物品").tag(TermType.item)
                Text("头衔").tag(TermType.title)
                Text("其他").tag(TermType.other)
            }
            .labelsHidden()
            .frame(width: 80)
            .onChange(of: draft.type) { _, _ in commit() }
            Spacer()
            LockBadge(locked: term.locked)
            DeleteButton(what: "术语", action: onDelete)
        }
        .onChange(of: term) { _, new in if !editing { draft = new } }
        .onChange(of: editing) { _, now in if !now { commit() } }
        .onDisappear { commit() }
    }

    private func commit() {
        guard draft != term, !draft.zh.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        onSave(draft)
    }
}

private struct AddressRow: View {
    let address: GlossaryAddress
    let from: String
    let to: String
    let onSave: (GlossaryAddress) -> Void
    let onDelete: () -> Void
    @State private var zh: String
    @FocusState private var editing: Bool

    init(address: GlossaryAddress, from: String, to: String,
         onSave: @escaping (GlossaryAddress) -> Void, onDelete: @escaping () -> Void) {
        self.address = address
        self.from = from
        self.to = to
        self.onSave = onSave
        self.onDelete = onDelete
        _zh = State(initialValue: address.zh)
    }

    var body: some View {
        HStack(spacing: 10) {
            Text("\(from) → \(to)").frame(width: 160, alignment: .leading)
                .help("\(from) 当面称呼 \(to)")
            Text(address.ko).frame(width: 90, alignment: .leading).textSelection(.enabled)
            Image(systemName: "arrow.right").foregroundStyle(.tertiary)
            TextField("中文叫法", text: $zh)
                .frame(width: 140)
                .focused($editing)
                .onSubmit(commit)
                .help("中文里自然的叫法；离开输入框或回车即保存")
            Spacer()
            LockBadge(locked: address.locked)
            DeleteButton(what: "称呼", action: onDelete)
        }
        .onChange(of: address) { _, new in if !editing { zh = new.zh } }
        .onChange(of: editing) { _, now in if !now { commit() } }
        .onDisappear { commit() }
    }

    private func commit() {
        let value = zh.trimmingCharacters(in: .whitespaces)
        guard value != address.zh, !value.isEmpty else { return }
        var updated = address
        updated.zh = value
        onSave(updated)
    }
}

private struct AddRow: View {
    let koPrompt: String
    let zhPrompt: String
    let onAdd: (String, String) -> Void
    @State private var ko = ""
    @State private var zh = ""

    var body: some View {
        HStack(spacing: 10) {
            TextField(koPrompt, text: $ko).frame(width: 90)
            Image(systemName: "arrow.right").foregroundStyle(.tertiary)
            TextField(zhPrompt, text: $zh).frame(width: 110).onSubmit(add)
            Button("添加", systemImage: "plus", action: add)
                .disabled(ko.trimmingCharacters(in: .whitespaces).isEmpty || zh.trimmingCharacters(in: .whitespaces).isEmpty)
                .help("手动添加一条（会锁定，提取不会改动它）")
            Spacer()
        }
        .foregroundStyle(.secondary)
    }

    private func add() {
        let k = ko.trimmingCharacters(in: .whitespaces), z = zh.trimmingCharacters(in: .whitespaces)
        guard !k.isEmpty, !z.isEmpty else { return }
        onAdd(k, z)
        ko = ""
        zh = ""
    }
}

private struct LockBadge: View {
    let locked: Bool

    var body: some View {
        Image(systemName: locked ? "lock.fill" : "sparkles")
            .foregroundStyle(locked ? Color.secondary : Color.accentColor)
            .frame(width: 18)
            .help(locked ? "你改过或手动添加：以后的提取不会改动它" : "由 DeepSeek 提取：改一下就会锁定")
    }
}

private struct DeleteButton: View {
    let what: String
    let action: () -> Void

    var body: some View {
        Button("删除", systemImage: "trash", role: .destructive, action: action)
            .labelStyle(.iconOnly)
            .buttonStyle(.borderless)
            .help("删除这个\(what)")
    }
}
