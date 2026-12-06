import Foundation
import Observation

/// Review state for one chapter: loading, detection, edits with undo/redo, and the chapter review flag.
///
/// The reviewer reads the chapter top to bottom, adds what the detector missed and deletes
/// what it got wrong, then finishes the review once for the whole chapter.
///
/// The engine owns the file; every change is an edit request whose response replaces
/// `document`. Undo is our own stack of inverse operations (so it works the same in
/// tests and in the app, and survives the round trip to the engine).
@MainActor
@Observable
public final class ReviewSession {
    public struct Edit: Sendable, Equatable {
        public var name: String
        public var ops: [RegionOp]
        public var inverse: [RegionOp]
    }

    public let path: String
    private let client: EngineClient

    public private(set) var layout: StripLayout?
    public private(set) var document: ChapterRegions?
    /// The slice files changed since the regions were saved.
    public private(set) var stale = false
    public private(set) var job: JobStatus?
    /// Names, terms and forms of address of the series this chapter belongs to.
    public private(set) var glossary: GlossaryState?
    /// Languages of this work.
    public private(set) var work: WorkSettingsState?
    /// The work's target language (simplified Chinese until loaded).
    public var targetLanguage: String { work?.settings.targetLanguage ?? "zh-Hans" }

    /// Replacement rules of this work (applied after polishing).
    public private(set) var rules: SeriesRules?
    /// The Korean SFX dictionary (built-in + the user's entries), shared by every work.
    public private(set) var sfxDictionary: SfxDictionaryState?
    public private(set) var lastError: EngineError?
    public private(set) var isWorking = false
    public var selection: String?

    private(set) var undoStack: [Edit] = []
    private(set) var redoStack: [Edit] = []

    public init(path: String, client: EngineClient) {
        self.path = path
        self.client = client
    }

    // MARK: Derived state

    public var regions: [ReviewRegion] { document?.regions ?? [] }
    public var selectedRegion: ReviewRegion? { selection.flatMap { id in regions.first { $0.id == id } } }
    /// The whole chapter was reviewed by a person (cleared when re-detection adds regions).
    public var isReviewComplete: Bool { document?.reviewedAt != nil }
    /// A detection or OCR job is running.
    public var isDetecting: Bool { job.map { !$0.state.isFinished } ?? false }
    public var hasText: Bool { document?.ocr != nil }
    /// Free-text regions OCR thinks are sound effects, waiting for a decision.
    public var sfxSuggestions: [ReviewRegion] { regions.filter { $0.sfxHint && $0.kind != .sfx } }

    /// Index of each region in reading order, 1-based, for labels.
    public var numbers: [String: Int] {
        Dictionary(uniqueKeysWithValues: regions.enumerated().map { ($1.id, $0 + 1) })
    }

    public var canUndo: Bool { !undoStack.isEmpty && !isWorking }
    public var canRedo: Bool { !redoStack.isEmpty && !isWorking }
    public var undoName: String? { undoStack.last?.name }
    public var redoName: String? { redoStack.last?.name }

    public func clearError() { lastError = nil }

    /// Surfaces an app-side failure (e.g. export) in the same banner as engine errors.
    public func reportError(_ error: EngineError) { lastError = error }

    // MARK: Loading and detection

    public func load() async {
        await run { () throws(EngineError) in
            let state = try await self.client.chapterState(path: self.path)
            self.layout = state.layout
            self.document = state.regions
            self.stale = state.stale
        }
        if sfxDictionary == nil { await loadSfxDictionary() }
        if work == nil { await loadWork() }
    }

    // MARK: Work languages

    public func loadWork() async {
        do {
            work = try await client.workSettings(path: path)
        } catch {
            lastError = error
        }
    }

    /// Sets the work's languages; with `convertChapter`, this chapter's translations follow the new script.
    public func setLanguages(source: String, target: String, convertChapter: Bool) async {
        if work == nil { await loadWork() }
        guard let current = work else { return }
        let previousTarget = current.settings.targetLanguage
        do {
            work = try await client.saveWorkSettings(
                path: path, baseRevision: current.settings.revision, source: source, target: target)
            lastError = nil
        } catch {
            if error.isConflict { await loadWork() }
            lastError = error
            return
        }
        if convertChapter, previousTarget != target, hasPolish {
            await convertTranslations(to: target)
        }
    }

    /// The work's lettering defaults (dialogue / SFX / captions).
    public var typesetDefaults: TypesetDefaults { work?.settings.typesetDefaults ?? TypesetDefaults() }

    public func saveTypesetDefaults(_ defaults: TypesetDefaults) async {
        if work == nil { await loadWork() }
        guard let current = work else { return }
        do {
            work = try await client.saveTypesetDefaults(path: path, baseRevision: current.settings.revision, defaults: defaults)
            lastError = nil
        } catch {
            if error.isConflict { await loadWork() }
            lastError = error
        }
    }

    /// Converts this chapter's translations to `target` (keeps the "edited by hand" flags).
    public func convertTranslations(to target: String) async {
        do {
            document = try await client.convertChapter(path: path, to: target)
            undoStack.removeAll()  // the engine rewrote the texts
            redoStack.removeAll()
        } catch {
            lastError = error
        }
    }

    /// Simplified Chinese (dictionary entries…) in the work's target script.
    public func inTargetScript(_ text: String) async -> String {
        guard isTraditional(targetLanguage) else { return text }
        return (try? await client.convert([text], to: targetLanguage).first) ?? text
    }

    /// Runs detection and merges it in; human-reviewed regions are kept by the engine.
    /// `restoreDeleted`: also bring back auto regions the user deleted (normally they stay away).
    public func detect(restoreDeleted: Bool = false) async {
        await runJob { () throws(EngineError) in
            try await self.client.startDetection(path: self.path, restoreDeleted: restoreDeleted)
        }
    }

    /// Auto regions the user deleted, which detection leaves out.
    public var deletedCount: Int { document?.suppressed.count ?? 0 }

    /// Local Hy-MT2 drafts for every region with real source text (SFX come later, at polish time).
    public func draftTranslate() async {
        await runJob { () throws(EngineError) in try await self.client.startDraft(path: self.path) }
    }

    /// The chapter passed the glossary extraction and its minors check (translation is allowed).
    public var translationAllowed: Bool {
        guard let check = glossary?.check else { return false }
        return !check.minorHit
    }

    public var hasDraft: Bool { document?.draft != nil }
    public var hasPolish: Bool { document?.polish != nil }
    public var hasClean: Bool { document?.clean != nil }

    /// Erases the source text where a translation will go (one clean image per slice).
    public func cleanImages() async {
        await runJob { () throws(EngineError) in try await self.client.startClean(path: self.path) }
    }

    /// Brush touch-up of the clean images (repair with LaMa, restore the original, or paint `color`).
    public func patchClean(
        _ mode: BrushMode, _ strokes: [BrushStroke], color: String? = nil, translucent: Bool? = nil
    ) async {
        guard !strokes.isEmpty else { return }
        await runJob { () throws(EngineError) in
            try await self.client.startCleanPatch(
                path: self.path, mode: mode, strokes: strokes, color: color, translucent: translucent
            )
        }
    }

    /// Puts the whole box of region `id` back to the original image (text included): a clean start
    /// before 智能去字 where the automatic erase smeared the box (作品W2 1화 #7). Undoable.
    public func restoreBox(_ id: String) async {
        guard let region = regions.first(where: { $0.id == id }), let box = (region.textBox ?? region.bubbleBox)?.rect else { return }
        let radius = 40.0
        var strokes: [BrushStroke] = []
        var y = box.minY + radius * 0.5
        while y < box.maxY + radius * 0.5 {
            strokes.append(BrushStroke(points: [CGPoint(x: box.minX, y: y), CGPoint(x: box.maxX, y: y)], radius: radius))
            y += radius * 1.5
        }
        await patchClean(.restore, Array(strokes.prefix(200)))
    }

    /// Puts the original back in the boxes of `ids` except where their letters are: artwork the
    /// erase repainted around the letters returns, the text stays gone. Undoable.
    public func restoreAroundText(_ ids: [String]) async {
        guard !ids.isEmpty else { return }
        await runJob { () throws(EngineError) in
            try await self.client.startCleanRestore(path: self.path, regionIds: ids)
        }
    }

    /// Re-erases the boxes of `ids` from the original with `method`: "nano_banana" (Gemini's image
    /// model, for lettering the usual erase smears) or "auto" (back to the usual erase). The choice
    /// is remembered per region, so a full re-erase keeps it. Undoable.
    public func cleanRegions(_ ids: [String], method: String) async {
        guard !ids.isEmpty else { return }
        await runJob { () throws(EngineError) in
            try await self.client.startCleanRegions(path: self.path, regionIds: ids, method: method)
        }
    }

    /// Lets Gemini look at the original SFX lettering again: how it runs and which art style is
    /// closest. nil: every SFX drafted before Gemini reported that. Translations are left as they are.
    public func askSfxLook(_ ids: [String]? = nil) async {
        await runJob { () throws(EngineError) in try await self.client.startSfxLook(path: self.path, regionIds: ids) }
    }

    /// Undoes the newest brush touch-up.
    public func undoCleanPatch() async {
        do {
            document = try await client.undoCleanPatch(path: path)
            lastError = nil
        } catch {
            lastError = error
        }
    }
    /// SFX translations DeepSeek inferred from context only: the ones worth a glance.
    public var guessedSfx: [ReviewRegion] { regions.filter { $0.sfxGuessed && $0.translation != nil } }

    /// SFX that still need a person: guessed, untranslated, or flagged (e.g. a likely misdetection).
    public var pendingSfx: [ReviewRegion] {
        regions.filter { r in
            let isSfx = r.kind == .sfx || r.sfxHint || r.sfxReading != nil || r.sfxRead != nil
            return isSfx && !r.translationEdited && (r.sfxGuessed || r.translation == nil || r.polishNote != nil)
        }
    }

    // MARK: Find / replace and rules

    /// Regions whose `field` contains a match, in reading order.
    public func matches(_ field: TextKind, _ replacer: TextReplacer) -> [ReviewRegion] {
        regions.filter { region in field.value(of: region).map { !replacer.ranges(in: $0).isEmpty } ?? false }
    }

    /// Replaces in `field` of the given regions (all matches when nil) as one undoable edit.
    /// Returns how many regions changed.
    @discardableResult
    public func replace(_ field: TextKind, _ replacer: TextReplacer, in ids: [String]? = nil) async -> Int {
        let wanted = ids.map(Set.init)
        let ops: [RegionOp] = matches(field, replacer).compactMap { region in
            guard wanted?.contains(region.id) ?? true, let old = field.value(of: region) else { return nil }
            let new = replacer.apply(old)
            return new == old ? nil : .update(field.update(region.id, new))
        }
        guard !ops.isEmpty else { return 0 }
        await apply(ops.count == 1 ? "替换" : "全部替换（\(ops.count) 处）", ops)
        return ops.count
    }

    public func loadRules() async {
        do {
            rules = try await client.seriesRules(path: path)
        } catch {
            lastError = error
        }
    }

    public func saveRules(_ list: [ReplaceRule]) async {
        if rules == nil { await loadRules() }
        guard let current = rules else { return }
        do {
            rules = try await client.saveSeriesRules(path: path, baseRevision: current.revision, rules: list)
        } catch {
            if error.isConflict { await loadRules() }
            lastError = error
        }
    }

    /// Runs every enabled rule over this chapter's translations as one undoable edit.
    @discardableResult
    public func applyRulesToChapter() async -> Int {
        let active = (rules?.rules ?? []).filter(\.enabled).compactMap {
            TextReplacer(find: $0.find, replace: $0.replace, regex: $0.regex)
        }
        guard !active.isEmpty else { return 0 }
        let ops: [RegionOp] = regions.compactMap { region in
            guard let old = region.translation else { return nil }
            let new = active.reduce(old) { $1.apply($0) }
            return new == old ? nil : .update(RegionUpdate(id: region.id, translation: new))
        }
        guard !ops.isEmpty else { return 0 }
        await apply("套用替换规则（\(ops.count) 处）", ops)
        return ops.count
    }

    // MARK: SFX dictionary

    public func loadSfxDictionary() async {
        do {
            sfxDictionary = try await client.sfxDictionary()
        } catch {
            lastError = error
        }
    }

    /// Dictionary SFX (each with all its renderings) for a region: the closest to what was read
    /// when `query` is empty, else those matching the query in Korean, Chinese or meaning.
    public func sfxSuggestions(
        for region: ReviewRegion, query: String, limit: Int = 6
    ) -> [(ko: String, renderings: [SfxEntry])] {
        guard let groups = sfxDictionary?.grouped else { return [] }
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if q.isEmpty {
            let seen = region.sfxReading ?? region.sfxRead ?? region.sourceText ?? ""
            guard !seen.isEmpty else {
                return Array(groups.filter { $0.renderings.contains { $0.origin == .user } }.prefix(limit))
            }
            return Array(groups.map { ($0, Jamo.similarity(seen, $0.ko)) }.sorted { $0.1 > $1.1 }.prefix(limit).map(\.0))
        }
        let matches = groups.filter { g in
            g.ko.contains(q) || g.renderings.contains { $0.zh.contains(q) || $0.meaning.contains(q) }
        }
        let ranked = (matches.isEmpty ? groups : matches)
            .map { g in (g, max(Jamo.similarity(q, g.ko), g.renderings.contains { $0.zh == q } ? 1 : 0)) }
            .sorted { $0.1 > $1.1 }
        return Array(ranked.prefix(limit).map(\.0))
    }

    /// A person decides what an SFX says: its Korean and the Chinese drawn on the page.
    /// With `remember`, the pair goes into the Korean SFX dictionary for every later chapter and work.
    public func confirmSfx(_ id: String, ko: String, zh: String, remember: Bool) async {
        let ko = ko.trimmingCharacters(in: .whitespacesAndNewlines)
        let zh = zh.trimmingCharacters(in: .whitespacesAndNewlines)
        guard region(id) != nil, !zh.isEmpty else { return }
        let onPage = await inTargetScript(zh)  // the dictionary is kept in simplified Chinese
        await apply("确认拟声词", [.update(RegionUpdate(id: id, translation: onPage, sfxReading: ko.isEmpty ? nil : ko))])
        if remember, !ko.isEmpty { await editSfxDictionary([.upsert(ko: ko, zh: zh)]) }
    }

    /// Accepts the current translations of these SFX as checked by a person (DeepSeek's guess was
    /// right): they leave the 待确认 list and a later polish keeps them. One undoable edit.
    public func confirmSfxTranslations(_ ids: [String]) async {
        let ops: [RegionOp] = ids.compactMap { id in
            guard let r = region(id), let text = r.translation, !text.isEmpty else { return nil }
            return .update(RegionUpdate(id: id, translation: text))
        }
        guard !ops.isEmpty else { return }
        await apply(ops.count == 1 ? "确认拟声词" : "确认 \(ops.count) 个拟声词", ops)
    }

    /// Edits the user's SFX entries; on a stale revision reloads and retries once.
    public func editSfxDictionary(_ ops: [SfxOp]) async {
        if sfxDictionary == nil { await loadSfxDictionary() }
        for attempt in 0..<2 {
            guard let state = sfxDictionary else { return }
            do {
                sfxDictionary = try await client.editSfxDictionary(baseRevision: state.revision, ops: ops)
                return
            } catch {
                if error.isConflict, attempt == 0 { await loadSfxDictionary(); continue }
                lastError = error
                return
            }
        }
    }

    /// DeepSeek polish of the whole chapter (dialogue from source + draft, SFX inferred from context).
    public func polish() async {
        await runJob { () throws(EngineError) in try await self.client.startPolish(path: self.path) }
    }

    /// Re-drafts just these regions with the local model (overwrites hand edits of their drafts).
    public func redraft(_ ids: [String]) async {
        guard !ids.isEmpty else { return }
        await runJob { () throws(EngineError) in try await self.client.startDraft(path: self.path, regionIds: ids) }
    }

    /// Re-polishes just these regions with DeepSeek, the whole chapter as context
    /// (overwrites hand edits of their translations).
    public func repolish(_ ids: [String]) async {
        guard !ids.isEmpty else { return }
        await runJob { () throws(EngineError) in try await self.client.startPolish(path: self.path, regionIds: ids) }
    }

    /// Corrects the final translation; polishing then never overwrites it.
    public func setTranslation(_ id: String, _ text: String) async {
        guard let region = region(id), region.translation ?? "" != text else { return }
        await apply("修改译文", [.update(RegionUpdate(id: id, translation: text))])
    }

    /// Manual lettering for a region (nil or an empty style: back to automatic). One undo step.
    public func setTypeset(_ id: String, _ style: TypesetStyle?) async {
        guard let region = region(id) else { return }
        let next = (style?.isEmpty ?? true) ? nil : style
        guard region.typeset != next else { return }
        let update = next.map { RegionUpdate(id: id, typeset: $0) } ?? RegionUpdate(id: id, clearTypeset: true)
        await apply("调整排版", [.update(update)])
    }

    /// Corrects a draft; re-drafting then never overwrites it.
    public func setDraftText(_ id: String, _ text: String) async {
        guard let region = region(id), region.draftText ?? "" != text else { return }
        await apply("修改初译", [.update(RegionUpdate(id: id, draftText: text))])
    }

    /// Extracts characters, terms and forms of address of this chapter with DeepSeek.
    public func extractGlossary() async {
        await runJob { () throws(EngineError) in try await self.client.startGlossary(path: self.path) }
        await loadGlossary()
    }

    public func loadGlossary() async {
        do throws(EngineError) {
            glossary = try await client.glossary(path: path)
        } catch {
            lastError = error
        }
    }

    /// Saves human glossary edits (they become locked). Reloads on a revision conflict.
    /// Saves glossary edits. Upserts and deletes are whole-entry, so on a stale revision (two edits
    /// sent back to back — a name, then the gender picker) the latest glossary is read and the same
    /// ops sent once more instead of losing the second edit.
    public func editGlossary(_ ops: [GlossaryOp]) async {
        for attempt in 0..<2 {
            guard let state = glossary else { return }
            do throws(EngineError) {
                let updated = try await client.editGlossary(path: path, baseRevision: state.glossary.revision, ops: ops)
                glossary?.glossary = updated
                lastError = nil
                return
            } catch {
                if error.isConflict, attempt == 0 {
                    await loadGlossary()
                    continue
                }
                lastError = error
                return
            }
        }
    }

    /// Recognizes source text (requires a finished review); SFX and corrected texts are skipped.
    public func recognizeText() async {
        await runJob { () throws(EngineError) in try await self.client.startOCR(path: self.path) }
    }

    private func runJob(_ start: @MainActor () async throws(EngineError) -> JobStatus) async {
        guard !isDetecting else { return }
        lastError = nil
        do throws(EngineError) {
            let started = try await start()
            job = started
            let status = try await follow(started)
            if status.state == .failed {
                lastError = .http(status: 500, code: status.error?.code, message: status.error?.message)
            }
        } catch {
            lastError = error
        }
        // Never leave a running job behind: it would block every later job and keep the bar up.
        if let current = job, !current.state.isFinished { job = nil }
        // The engine rewrote the document: old inverse ops may no longer apply.
        undoStack.removeAll()
        redoStack.removeAll()
        await load()
    }

    /// Follows a job to its end: live events, and if that stream drops (a long silent DeepSeek
    /// call once timed it out and left the UI stuck, 2026-11-06), polling until the job finishes.
    private func follow(_ started: JobStatus) async throws(EngineError) -> JobStatus {
        var status = started
        do {
            for try await update in client.jobEvents(id: started.id) {
                status = update
                job = update
            }
        } catch {
            // fall through to polling
        }
        while !status.state.isFinished {
            try? await Task.sleep(for: .seconds(1))
            status = try await client.job(id: started.id)
            job = status
        }
        return status
    }

    // MARK: Editing

    /// Finish the review (every region becomes human-approved, so re-detection keeps them) or reopen it.
    public func setReviewComplete(_ complete: Bool) async {
        guard let document, !isWorking else { return }
        isWorking = true
        defer { isWorking = false }
        do {
            self.document = try await client.setReview(path: path, baseRevision: document.revision, complete: complete)
            lastError = nil
        } catch {
            lastError = error
            if error.isConflict {
                isWorking = false
                await load()
                lastError = error
            }
        }
    }

    /// Corrects the source text; the engine then never overwrites it with OCR.
    public func setSourceText(_ id: String, _ text: String) async {
        guard let region = region(id), region.sourceText ?? "" != text else { return }
        await apply("修改原文", [.update(RegionUpdate(id: id, sourceText: text))])
    }

    /// Accepts SFX suggestions: the regions become SFX (tagged, not translated) in one undoable step.
    public func acceptSfx(_ ids: [String]) async {
        let ops = ids.compactMap { id -> RegionOp? in
            guard let region = region(id), region.kind != .sfx else { return nil }
            return .update(RegionUpdate(id: id, kind: .sfx))
        }
        guard !ops.isEmpty else { return }
        await apply(ops.count == 1 ? "改为拟声词" : "\(ops.count) 个改为拟声词", ops)
    }

    /// "Not an SFX": keeps the kind and drops the suggestion.
    public func dismissSfx(_ id: String) async {
        await apply("不是拟声词", [.update(RegionUpdate(id: id, sfxHint: false))])
    }

    public func setKind(_ id: String, _ kind: RegionKind) async {
        guard let region = region(id), region.kind != kind else { return }
        await apply("更改类型", [.update(RegionUpdate(id: id, kind: kind))])
    }

    /// Move/resize; pass only the boxes that changed.
    public func setBoxes(_ id: String, bubble: Box? = nil, text: Box? = nil, name: String = "调整区域") async {
        guard bubble != nil || text != nil else { return }
        await apply(name, [.update(RegionUpdate(id: id, bubbleBox: bubble, textBox: text))])
    }

    public func delete(_ id: String) async {
        await apply("删除区域", [.delete(id: id)])
    }

    /// Adds a region the detector missed. Drawn by a person, so it starts confirmed.
    @discardableResult
    public func create(kind: RegionKind, box: Box) async -> String? {
        let id = "m-" + UUID().uuidString.lowercased().replacingOccurrences(of: "-", with: "").prefix(12)
        let region = ReviewRegion(
            id: id, kind: kind, origin: .manual,
            bubbleBox: kind == .bubble ? box : nil, textBox: kind == .bubble ? nil : box,
            score: nil, review: .confirmed, edited: false
        )
        await apply("新增区域", [.create(region)])
        guard lastError == nil else { return nil }
        selection = id
        return id
    }

    public func undo() async {
        guard let edit = undoStack.last, !isWorking else { return }
        if await send(edit.inverse) {
            undoStack.removeLast()
            redoStack.append(edit)
        }
    }

    public func redo() async {
        guard let edit = redoStack.last, !isWorking else { return }
        if await send(edit.ops) {
            redoStack.removeLast()
            undoStack.append(edit)
        }
    }

    // MARK: Internals

    private func region(_ id: String) -> ReviewRegion? { regions.first { $0.id == id } }

    /// Applies arbitrary ops as one undoable step named `name`.
    public func apply(_ name: String, _ ops: [RegionOp]) async {
        guard let document else { return }
        let inverse = Self.inverse(of: ops, in: document)
        if await send(ops) {
            undoStack.append(Edit(name: name, ops: ops, inverse: inverse))
            redoStack.removeAll()
        }
    }

    /// Sends ops; on success replaces the document. On a revision conflict reloads and reports it.
    private func send(_ ops: [RegionOp]) async -> Bool {
        guard let document, !isWorking else { return false }
        isWorking = true
        defer { isWorking = false }
        do {
            self.document = try await client.editRegions(path: path, baseRevision: document.revision, ops: ops)
            lastError = nil
            if let selection, region(selection) == nil { self.selection = nil }
            return true
        } catch {
            lastError = error
            if error.isConflict {
                undoStack.removeAll()
                redoStack.removeAll()
                isWorking = false
                await load()
                lastError = error
            }
            return false
        }
    }

    private func run(_ body: @MainActor () async throws(EngineError) -> Void) async {
        isWorking = true
        defer { isWorking = false }
        do {
            try await body()
            lastError = nil
        } catch {
            lastError = error
        }
    }

    /// Operations that restore `document` after `ops` are applied. Ops must target distinct ids.
    nonisolated static func inverse(of ops: [RegionOp], in document: ChapterRegions) -> [RegionOp] {
        let byId = Dictionary(uniqueKeysWithValues: document.regions.map { ($0.id, $0) })
        return ops.reversed().compactMap { op in
            switch op {
            case .create(let region):
                return .delete(id: region.id)
            case .delete(let id):
                return byId[id].map { .create($0) }
            case .update(let update):
                guard let old = byId[update.id] else { return nil }
                // Restore every field: a kind change can move boxes around on the engine side.
                return .update(RegionUpdate(
                    id: old.id,
                    kind: old.kind,
                    bubbleBox: old.bubbleBox,
                    textBox: old.textBox,
                    clearBubbleBox: old.bubbleBox == nil,
                    clearTextBox: old.textBox == nil,
                    review: old.review,
                    sourceText: update.sourceText != nil ? (old.sourceText ?? "") : nil,
                    sfxHint: old.sfxHint,
                    draftText: update.draftText != nil ? (old.draftText ?? "") : nil,
                    translation: update.translation != nil ? (old.translation ?? "") : nil,
                    sfxReading: update.sfxReading != nil ? (old.sfxReading ?? "") : nil,
                    typeset: (update.typeset != nil || update.clearTypeset) ? old.typeset : nil,
                    clearTypeset: (update.typeset != nil || update.clearTypeset) && old.typeset == nil
                ))
            }
        }
    }
}
