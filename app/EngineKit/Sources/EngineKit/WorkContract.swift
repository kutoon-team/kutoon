import Foundation

/// Languages of one work (mirrors `WorkSettings` / `WorkSettingsState`).
public struct WorkSettings: Codable, Sendable, Equatable {
    public var schemaVersion: Int
    public var revision: Int
    public var sourceLanguage: String
    public var targetLanguage: String
    public var typesetDefaults: TypesetDefaults

    private enum CodingKeys: String, CodingKey { case schemaVersion, revision, sourceLanguage, targetLanguage, typesetDefaults }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        schemaVersion = try c.decode(Int.self, forKey: .schemaVersion)
        revision = try c.decode(Int.self, forKey: .revision)
        sourceLanguage = try c.decode(String.self, forKey: .sourceLanguage)
        targetLanguage = try c.decode(String.self, forKey: .targetLanguage)
        typesetDefaults = try c.decodeIfPresent(TypesetDefaults.self, forKey: .typesetDefaults) ?? TypesetDefaults()
    }
}

/// Lettering defaults of one kind of text in a work; nil fields keep the built-in automatic values.
public struct CategoryDefaults: Codable, Sendable, Equatable, Hashable {
    /// Dialogue only: largest size as a share of the page width (built-in 0.06).
    public var sizeRatio: Double?
    /// `#RRGGBB` or `none`.
    public var strokeColor: String?
    public var strokeWidth: Double?
    public var lineSpacing: Double?

    public init(sizeRatio: Double? = nil, strokeColor: String? = nil, strokeWidth: Double? = nil, lineSpacing: Double? = nil) {
        self.sizeRatio = sizeRatio
        self.strokeColor = strokeColor
        self.strokeWidth = strokeWidth
        self.lineSpacing = lineSpacing
    }
}

/// Work-wide lettering defaults (dialogue / SFX / captions); a region's own adjustments win.
public struct TypesetDefaults: Codable, Sendable, Equatable, Hashable {
    public var dialogue = CategoryDefaults()
    public var sfx = CategoryDefaults()
    public var caption = CategoryDefaults()
    public init() {}

    public enum Category: String, CaseIterable, Sendable { case dialogue, sfx, caption }

    public subscript(category: Category) -> CategoryDefaults {
        get {
            switch category {
            case .dialogue: dialogue
            case .sfx: sfx
            case .caption: caption
            }
        }
        set {
            switch category {
            case .dialogue: dialogue = newValue
            case .sfx: sfx = newValue
            case .caption: caption = newValue
            }
        }
    }

    public static func category(of region: ReviewRegion) -> Category {
        if Typesetter.isSfx(region) { return .sfx }
        return region.kind == .bubble ? .dialogue : .caption
    }

    /// A region's manual style with the work's defaults filled in where it has none.
    public func effective(_ region: ReviewRegion) -> TypesetStyle {
        let d = self[Self.category(of: region)]
        var style = region.typeset ?? TypesetStyle()
        if style.strokeColor == nil { style.strokeColor = d.strokeColor }
        if style.strokeWidth == nil { style.strokeWidth = d.strokeWidth }
        if style.lineSpacing == nil { style.lineSpacing = d.lineSpacing }
        return style
    }
}

struct TypesetDefaultsEditRequest: Encodable {
    var path: String
    var baseRevision: Int
    var typesetDefaults: TypesetDefaults
}

public struct LanguageOption: Codable, Sendable, Equatable, Identifiable, Hashable {
    public var code: String
    public var name: String
    public var supported: Bool
    public var id: String { code }
}

public struct WorkSettingsState: Codable, Sendable, Equatable {
    public var settings: WorkSettings
    public var saved: Bool
    public var sources: [LanguageOption]
    public var targets: [LanguageOption]

    public func sourceName(_ code: String) -> String { sources.first { $0.code == code }?.name ?? code }
    public func targetName(_ code: String) -> String { targets.first { $0.code == code }?.name ?? code }
}

/// Short label for a target (简中 / 繁中 / 繁中·台 / 繁中·港).
public func shortTargetName(_ code: String) -> String {
    switch code {
    case "zh-Hans": "简中"
    case "zh-Hant": "繁中"
    case "zh-TW": "繁中·台"
    case "zh-HK": "繁中·港"
    default: code
    }
}

/// Traditional-script targets use the TC variants of fonts.
public func isTraditional(_ target: String) -> Bool { target != "zh-Hans" }

struct WorkSettingsEditRequest: Encodable {
    var path: String
    var baseRevision: Int
    var sourceLanguage: String
    var targetLanguage: String
}

struct ConvertRequest: Encodable {
    var texts: [String]
    var targetLanguage: String
}

struct ConvertResponse: Decodable {
    var texts: [String]
}

struct ChapterConvertRequest: Encodable {
    var path: String
    var targetLanguage: String
}
