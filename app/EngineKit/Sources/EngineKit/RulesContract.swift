import Foundation

/// A find/replace applied to final translations of a work (mirrors `ReplaceRule`).
public struct ReplaceRule: Codable, Sendable, Equatable, Hashable, Identifiable {
    public var find: String
    public var replace: String
    public var regex: Bool
    public var enabled: Bool
    public var id: String { "\(regex ? "re:" : "")\(find)" }

    public init(find: String, replace: String, regex: Bool = false, enabled: Bool = true) {
        self.find = find
        self.replace = replace
        self.regex = regex
        self.enabled = enabled
    }
}

public struct SeriesRules: Codable, Sendable, Equatable {
    public var schemaVersion: Int
    public var revision: Int
    public var rules: [ReplaceRule]
}

struct RulesEditRequest: Encodable {
    var path: String
    var baseRevision: Int
    var rules: [ReplaceRule]
}

/// The text fields find/replace works on.
public enum TextKind: String, CaseIterable, Sendable, Identifiable {
    case translation, draft, source
    public var id: String { rawValue }
    public var title: String {
        switch self {
        case .translation: "译文"
        case .draft: "初译"
        case .source: "原文"
        }
    }

    public func value(of region: ReviewRegion) -> String? {
        switch self {
        case .translation: region.translation
        case .draft: region.draftText
        case .source: region.sourceText
        }
    }

    func update(_ id: String, _ text: String) -> RegionUpdate {
        switch self {
        case .translation: RegionUpdate(id: id, translation: text)
        case .draft: RegionUpdate(id: id, draftText: text)
        case .source: RegionUpdate(id: id, sourceText: text)
        }
    }
}

/// Literal or regular-expression replacement; `$1` refers to a group, like the engine's rules.
public struct TextReplacer: Sendable {
    public let find: String
    public let replace: String
    public let regex: Bool
    private let expression: NSRegularExpression?

    /// nil when the pattern is not a valid regular expression.
    public init?(find: String, replace: String, regex: Bool) {
        guard !find.isEmpty else { return nil }
        self.find = find
        self.replace = replace
        self.regex = regex
        if regex {
            guard let e = try? NSRegularExpression(pattern: find) else { return nil }
            expression = e
        } else {
            expression = nil
        }
    }

    public func ranges(in text: String) -> [Range<String.Index>] {
        if let expression {
            return expression.matches(in: text, range: NSRange(text.startIndex..., in: text))
                .compactMap { Range($0.range, in: text) }
                .filter { !$0.isEmpty }
        }
        var out: [Range<String.Index>] = []
        var start = text.startIndex
        while let r = text.range(of: find, range: start..<text.endIndex) {
            out.append(r)
            start = r.upperBound
        }
        return out
    }

    public func apply(_ text: String) -> String {
        if let expression {
            return expression.stringByReplacingMatches(
                in: text, range: NSRange(text.startIndex..., in: text), withTemplate: replace)
        }
        return text.replacingOccurrences(of: find, with: replace)
    }
}
