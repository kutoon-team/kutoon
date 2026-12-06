import EngineKit
import Foundation
import Observation

/// One work (series) folder: its chapters with their progress, and batch runs over them.
///
/// Batches go in two phases with a person in between (2026-11-05): 「批量检测」 detects every
/// selected chapter that is not detected yet; after the user reviewed those chapters,
/// 「批量翻译」 runs 识别 → 术语 → 初译 → 润色 → 去字 (→ 导出) on the reviewed ones. Chapters run one
/// after another in reading order. The whole work shares one character table (glossary.json at
/// the work root, used whole by draft and polish); going in order lets each chapter's extraction
/// already see the characters of the chapters before it. Steps already done are skipped; a failing chapter is recorded and the run moves on.
@MainActor
@Observable
final class SeriesLibrary {
    enum Outcome: Equatable {
        case waiting
        case running(BatchStep)
        case done
        case skipped(String)
        case failed(String)
        case cancelled
    }

    let client: EngineClient
    /// What the user opened: the work folder or a chapter inside it.
    let path: String
    private(set) var state: SeriesState?
    private(set) var loadError: String?
    var selection: Set<String> = []

    // MARK: Run state
    private(set) var phase: BatchPlan.Phase?
    private(set) var outcomes: [String: Outcome] = [:]
    /// The chapter being processed (its job progress drives the bar).
    private(set) var active: ReviewSession?
    private(set) var stepsDone = 0
    private(set) var stepsTotal = 0
    private(set) var exportProgress: Double?
    private(set) var cancelRequested = false

    /// Default languages for a work opened for the first time (from Settings).
    var defaultLanguages: () -> (source: String, target: String) = { ("ko", "zh-Hans") }
    /// Called after a chapter was changed, so an open editor can reload it.
    var chapterChanged: (String) async -> Void = { _ in }

    init(path: String, client: EngineClient) {
        self.path = path
        self.client = client
    }

    var isRunning: Bool { phase != nil }
    var title: String { state?.title ?? URL(filePath: path).lastPathComponent }
    var chapters: [ChapterSummary] { state?.chapters ?? [] }

    /// Overall progress: finished steps plus the share of the running one.
    var fraction: Double {
        guard stepsTotal > 0 else { return 0 }
        let current = exportProgress ?? active?.job.flatMap { $0.state.isFinished ? nil : $0.fraction } ?? 0
        return min(1, (Double(stepsDone) + current) / Double(stepsTotal))
    }

    func refresh() async {
        do {
            let fresh = try await client.seriesChapters(path: state?.seriesRoot ?? path)
            state = fresh
            loadError = nil
            selection.formIntersection(fresh.chapters.map(\.path))
        } catch {
            loadError = error.localizedDescription
        }
    }

    /// Selected chapters (all chapters when nothing is selected) with their steps, in reading order.
    func plan(_ phase: BatchPlan.Phase, export: Bool) -> [(ChapterSummary, [BatchStep])] {
        let picked = selection.isEmpty ? chapters : chapters.filter { selection.contains($0.path) }
        return picked.map { ($0, BatchPlan.steps(for: $0, phase: phase, export: export)) }
    }

    /// Stops after the step that is running now (an engine job cannot be interrupted midway).
    func cancel() { cancelRequested = true }

    func run(_ phase: BatchPlan.Phase, export: Bool) async {
        guard !isRunning else { return }
        await refresh()
        let work = plan(phase, export: export)
        self.phase = phase
        cancelRequested = false
        stepsDone = 0
        stepsTotal = work.reduce(0) { $0 + $1.1.count }
        outcomes = [:]
        for (chapter, steps) in work {
            outcomes[chapter.path] = steps.isEmpty
                ? .skipped(BatchPlan.skipReason(for: chapter, phase: phase, export: export) ?? "无需处理")
                : .waiting
        }
        for (chapter, steps) in work where !steps.isEmpty {
            if cancelRequested {
                outcomes[chapter.path] = .cancelled
                continue
            }
            await process(chapter, steps)
            await chapterChanged(chapter.path)
            await refresh()
        }
        active = nil
        exportProgress = nil
        self.phase = nil
    }

    private func process(_ chapter: ChapterSummary, _ steps: [BatchStep]) async {
        let session = ReviewSession(path: chapter.path, client: client)
        active = session
        await session.load()
        if let error = session.lastError {
            outcomes[chapter.path] = .failed("读取失败：\(error.localizedDescription)")
            stepsDone += steps.count
            return
        }
        if let work = session.work, !work.saved {
            let languages = defaultLanguages()
            await session.setLanguages(source: languages.source, target: languages.target, convertChapter: false)
        }
        for (index, step) in steps.enumerated() {
            if cancelRequested {
                outcomes[chapter.path] = .cancelled
                stepsDone += steps.count - index
                return
            }
            outcomes[chapter.path] = .running(step)
            let failure = await perform(step, session)
            stepsDone += 1
            if let failure {
                outcomes[chapter.path] = failure
                stepsDone += steps.count - index - 1
                return
            }
        }
        outcomes[chapter.path] = .done
    }

    /// Runs one step; returns the outcome that ends this chapter early (nil to go on).
    private func perform(_ step: BatchStep, _ session: ReviewSession) async -> Outcome? {
        switch step {
        case .detect: await session.detect()
        case .ocr: await session.recognizeText()
        case .glossary:
            await session.extractGlossary()
            if session.lastError == nil, session.glossary?.check?.minorHit == true {
                return .skipped("未通过未成年人检查，不翻译")
            }
        case .draft: await session.draftTranslate()
        case .polish: await session.polish()
        case .clean: await session.cleanImages()
        case .export:
            guard let job = ChapterExport(session: session, seriesRoot: state?.seriesRoot) else {
                return .failed("导出：还没有去字底图")
            }
            exportProgress = 0
            defer { exportProgress = nil }
            let result = await Task.detached(priority: .userInitiated) {
                Result { try job.run { done, total in Task { @MainActor in self.exportProgress = Double(done) / Double(max(total, 1)) } } }
            }.value
            if case .failure(let error) = result { return .failed("导出：\(error.localizedDescription)") }
        }
        if let error = session.lastError { return .failed("\(step.title)：\(error.localizedDescription)") }
        return nil
    }
}
