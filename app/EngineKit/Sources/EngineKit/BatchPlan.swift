import Foundation

/// One engine step of a batch run over a chapter.
public enum BatchStep: String, Sendable, CaseIterable {
    case detect, ocr, glossary, draft, polish, clean, export

    public var title: String {
        switch self {
        case .detect: "检测"
        case .ocr: "识别"
        case .glossary: "术语"
        case .draft: "初译"
        case .polish: "润色"
        case .clean: "去字"
        case .export: "导出"
        }
    }
}

/// What a batch run does to each chapter. Two phases, with a person reviewing every chapter in
/// between: detection first, then (reviewed chapters only) the rest of the pipeline. Steps already
/// done are skipped, so a run can be repeated after adding chapters or after a failure.
public enum BatchPlan {
    public enum Phase: Sendable { case detect, translate }

    public static func steps(for chapter: ChapterSummary, phase: Phase, export: Bool) -> [BatchStep] {
        switch phase {
        case .detect:
            return chapter.detected ? [] : [.detect]
        case .translate:
            // Unreviewed chapters wait for a person; a failed minors check never gets translated.
            guard chapter.reviewed, !chapter.minorHit else { return [] }
            var steps: [BatchStep] = []
            if !chapter.ocr { steps.append(.ocr) }
            if !chapter.glossary { steps.append(.glossary) }
            if !chapter.draft { steps.append(.draft) }
            if !chapter.polish { steps.append(.polish) }
            if !chapter.clean { steps.append(.clean) }
            if export, !steps.isEmpty || chapter.exportedAt == nil { steps.append(.export) }
            return steps
        }
    }

    /// Why a selected chapter has nothing to do in this phase (nil when it has steps).
    public static func skipReason(for chapter: ChapterSummary, phase: Phase, export: Bool) -> String? {
        guard steps(for: chapter, phase: phase, export: export).isEmpty else { return nil }
        switch phase {
        case .detect: return "已检测"
        case .translate:
            if !chapter.detected { return "未检测" }
            if !chapter.reviewed { return "未审查" }
            if chapter.minorHit { return "未通过未成年人检查" }
            return "已全部完成"
        }
    }
}
