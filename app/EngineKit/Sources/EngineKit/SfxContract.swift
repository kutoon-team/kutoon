import Foundation

/// Language-level SFX dictionary (mirrors `SfxDictionaryState` etc. in shared/schema).
public enum SfxOrigin: String, Codable, Sendable { case builtin, user }

public struct SfxEntry: Codable, Sendable, Equatable, Hashable, Identifiable {
    public var ko: String
    public var zh: String
    public var meaning: String
    public var origin: SfxOrigin
    /// One SFX may have several renderings: each (ko, zh) pair is its own entry.
    public var id: String { ko + "\u{1F}" + zh }

    public init(ko: String, zh: String, meaning: String = "", origin: SfxOrigin = .user) {
        self.ko = ko
        self.zh = zh
        self.meaning = meaning
        self.origin = origin
    }
}

public struct SfxDictionaryState: Codable, Sendable, Equatable {
    public var language: String
    public var revision: Int
    public var entries: [SfxEntry]
}

public enum SfxOp: Sendable, Equatable {
    case upsert(ko: String, zh: String, meaning: String = "")
    /// Removes one rendering, or every rendering of the SFX when `zh` is nil.
    case delete(ko: String, zh: String? = nil)
}

extension SfxOp: Encodable {
    private enum Keys: String, CodingKey { case op, ko, zh, meaning }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: Keys.self)
        switch self {
        case .upsert(let ko, let zh, let meaning):
            try c.encode("upsert", forKey: .op)
            try c.encode(ko, forKey: .ko)
            try c.encode(zh, forKey: .zh)
            try c.encode(meaning, forKey: .meaning)
        case .delete(let ko, let zh):
            try c.encode("delete", forKey: .op)
            try c.encode(ko, forKey: .ko)
            try c.encodeIfPresent(zh, forKey: .zh)
        }
    }
}

struct SfxDictionaryRequest: Encodable { var language: String }

struct SfxEditRequest: Encodable {
    var language: String
    var baseRevision: Int
    var ops: [SfxOp]
}

extension SfxDictionaryState {
    /// The SFX letters without trailing dots and marks (하아… → 하아), as the engine keys them.
    public static func core(_ text: String) -> String {
        String(text.unicodeScalars.filter { !".…!-~,·? \n".unicodeScalars.contains($0) }.map(Character.init))
    }

    /// Renderings of one SFX, the user's most recent first.
    public func renderings(of ko: String) -> [SfxEntry] {
        let key = Self.core(ko)
        return key.isEmpty ? [] : entries.filter { Self.core($0.ko) == key }
    }

    /// Entries grouped by SFX, in dictionary order.
    public var grouped: [(ko: String, renderings: [SfxEntry])] {
        var order: [String] = []
        var groups: [String: [SfxEntry]] = [:]
        for e in entries {
            if groups[e.ko] == nil { order.append(e.ko) }
            groups[e.ko, default: []].append(e)
        }
        return order.map { ($0, groups[$0] ?? []) }
    }
}

/// Letter-level similarity of Hangul (syllables split into initial, vowel, final), as the engine snaps.
public enum Jamo {
    static func letters(_ text: String) -> [Int] {
        var out: [Int] = []
        for scalar in text.unicodeScalars {
            if ".…!-~,·? \n".unicodeScalars.contains(scalar) { continue }
            let code = Int(scalar.value) - 0xAC00
            if code >= 0, code < 11172 {
                out += [code / 588, 100 + (code % 588) / 28, 200 + code % 28]
            } else {
                out.append(1000 + Int(scalar.value))
            }
        }
        return out
    }

    public static func similarity(_ a: String, _ b: String) -> Double {
        let x = letters(a), y = letters(b)
        if x.isEmpty && y.isEmpty { return 1 }
        var prev = Array(0...y.count)
        for i in 1...max(1, x.count) where !x.isEmpty {
            var cur = [i] + Array(repeating: 0, count: y.count)
            for j in stride(from: 1, through: y.count, by: 1) {
                cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x[i - 1] == y[j - 1] ? 0 : 1))
            }
            prev = cur
        }
        let distance = x.isEmpty ? y.count : prev[y.count]
        return 1 - Double(distance) / Double(max(x.count, y.count))
    }
}
