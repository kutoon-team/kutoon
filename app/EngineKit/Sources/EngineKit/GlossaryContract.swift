import Foundation

// Mirrors the glossary models in `engine/src/kutoon_engine/schemas.py`.

public enum Gender: String, Codable, Sendable, CaseIterable {
    case m, f, unknown
}

public struct GlossaryAlias: Codable, Sendable, Equatable, Hashable {
    public var ko: String
    public var zh: String

    public init(ko: String, zh: String) {
        self.ko = ko
        self.zh = zh
    }
}

public struct GlossaryCharacter: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var ko: String
    public var zh: String
    public var gender: Gender
    public var role: String
    public var aliases: [GlossaryAlias]
    public var firstChapter: String
    public var locked: Bool

    public init(
        id: String, ko: String, zh: String, gender: Gender, role: String, aliases: [GlossaryAlias],
        firstChapter: String, locked: Bool
    ) {
        self.id = id
        self.ko = ko
        self.zh = zh
        self.gender = gender
        self.role = role
        self.aliases = aliases
        self.firstChapter = firstChapter
        self.locked = locked
    }
}

public enum TermType: String, Codable, Sendable, CaseIterable {
    case place, org, item, title, other
}

public struct GlossaryTerm: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var ko: String
    public var zh: String
    public var type: TermType
    public var firstChapter: String
    public var locked: Bool

    public init(id: String, ko: String, zh: String, type: TermType, firstChapter: String, locked: Bool) {
        self.id = id
        self.ko = ko
        self.zh = zh
        self.type = type
        self.firstChapter = firstChapter
        self.locked = locked
    }
}

public struct GlossaryAddress: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var fromId: String
    public var toId: String
    public var ko: String
    public var zh: String
    public var locked: Bool
}

public struct ChapterCheck: Codable, Sendable, Equatable {
    public var extractedAt: String
    public var minor: String  // "none" | "hit"
    public var minorWho: String
    public var minorEvidence: String

    public var minorHit: Bool { minor == "hit" }
}

public struct Glossary: Codable, Sendable, Equatable {
    public var schemaVersion: Int
    public var revision: Int
    public var characters: [GlossaryCharacter]
    public var terms: [GlossaryTerm]
    public var addresses: [GlossaryAddress]
    public var chapters: [String: ChapterCheck]
}

public struct GlossaryState: Codable, Sendable, Equatable {
    public var seriesRoot: String
    public var chapterKey: String
    public var glossary: Glossary

    /// The minors check of this chapter, once extraction ran.
    public var check: ChapterCheck? { glossary.chapters[chapterKey] }
}

public enum GlossaryOp: Sendable, Equatable {
    case upsertCharacter(GlossaryCharacter)
    case upsertTerm(GlossaryTerm)
    case upsertAddress(GlossaryAddress)
    case delete(kind: String, id: String)  // kind: character | term | address
}

extension GlossaryOp: Encodable {
    private enum Keys: String, CodingKey { case op, kind, id, character, term, address }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: Keys.self)
        switch self {
        case .upsertCharacter(let v):
            try c.encode("upsert", forKey: .op)
            try c.encode("character", forKey: .kind)
            try c.encode(v, forKey: .character)
        case .upsertTerm(let v):
            try c.encode("upsert", forKey: .op)
            try c.encode("term", forKey: .kind)
            try c.encode(v, forKey: .term)
        case .upsertAddress(let v):
            try c.encode("upsert", forKey: .op)
            try c.encode("address", forKey: .kind)
            try c.encode(v, forKey: .address)
        case .delete(let kind, let id):
            try c.encode("delete", forKey: .op)
            try c.encode(kind, forKey: .kind)
            try c.encode(id, forKey: .id)
        }
    }
}

struct GlossaryEditRequest: Encodable {
    var path: String
    var baseRevision: Int
    var ops: [GlossaryOp]
}
