import Foundation

/// Where one chapter of a work stands (mirrors `ChapterSummary`).
public struct ChapterSummary: Codable, Sendable, Equatable, Identifiable {
    public var path: String
    public var key: String
    public var title: String
    /// Its folder under 译图 (translated, e.g. 1_1화 → 第1话).
    public var exportName: String?
    public var images: Int
    public var detected: Bool
    public var regions: Int
    public var reviewed: Bool
    public var ocr: Bool
    /// Characters/terms extracted (this is also the minors check).
    public var glossary: Bool
    public var minorHit: Bool
    public var draft: Bool
    public var polish: Bool
    public var clean: Bool
    public var exportedAt: String?
    /// SFX still needing a person (guessed, untranslated, flagged).
    public var pendingSfx: Int

    public var id: String { path }

    /// The furthest step reached, for a short status badge.
    public var stage: Stage {
        if exportedAt != nil { return .exported }
        if clean { return .cleaned }
        if polish { return .polished }
        if draft { return .drafted }
        if ocr { return .recognized }
        if reviewed { return .reviewed }
        if detected { return .detected }
        return .new
    }

    public enum Stage: Int, Sendable, Comparable {
        case new, detected, reviewed, recognized, drafted, polished, cleaned, exported

        public var title: String {
            switch self {
            case .new: "未检测"
            case .detected: "待审查"
            case .reviewed: "已审查"
            case .recognized: "已识别"
            case .drafted: "已初译"
            case .polished: "已润色"
            case .cleaned: "已去字"
            case .exported: "已导出"
            }
        }

        public static func < (a: Stage, b: Stage) -> Bool { a.rawValue < b.rawValue }
    }
}

/// A work's chapters in reading order (mirrors `SeriesState`).
public struct SeriesState: Codable, Sendable, Equatable {
    public var seriesRoot: String
    public var title: String
    public var chapters: [ChapterSummary]
}

struct SeriesRequest: Codable, Sendable {
    var path: String
}
