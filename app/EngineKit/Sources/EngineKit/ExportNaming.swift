import Foundation

/// Chapter folder names in the reader's language, for the 译图 output (user 2026-11-07). Rules, not
/// a model: chapter folders follow a few patterns (1화, 제3화, 외전 2화, 프롤로그, 第3話, Chapter 7).
/// A name that still holds Hangul afterwards keeps its original form. Mirrors the engine's
/// `naming.export_name`; both are tested against `shared/fixtures/export_names.json`.
public enum ExportNaming {
    /// Whole words (longest first), simplified Chinese.
    private static let words: [(String, String)] = [
        ("특별외전", "特别外传"), ("최종화", "最终话"), ("프롤로그", "序章"), ("에필로그", "尾声"),
        ("번외편", "番外篇"), ("특별편", "特别篇"), ("외전", "外传"), ("후기", "后记"),
        ("휴재", "休刊"), ("공지", "公告"), ("완결", "完结"),
    ]

    private static let traditional: [Character: Character] = [
        "话": "話", "传": "傳", "声": "聲", "后": "後", "别": "別", "终": "終", "结": "結",
    ]

    private static let patterns: [(NSRegularExpression, String)] = [
        (#"시즌\s*(\d+)"#, "第$1季"),
        (#"제\s*(\d+)\s*화"#, "第$1话"),
        (#"(\d+)\s*화"#, "第$1话"),
        (#"(\d+)\s*부"#, "第$1部"),
        (#"(\d+)\s*권"#, "第$1卷"),
        (#"第\s*(\d+)\s*[話话]"#, "第$1话"),
        (#"(?i)\b(?:chapter|chap|ch|episode|ep)\.?\s*(\d+)\b"#, "第$1话"),
    ].map { (try! NSRegularExpression(pattern: $0.0), $0.1) }

    /// A leading ordering number ("1_1화") is dropped when the rest carries its own number.
    private static let prefix = try! NSRegularExpression(pattern: #"^(\d+)[_\-. ]+(?=.*\d)"#)

    public static func name(_ title: String, target: String = "zh-Hans") -> String {
        var name = replace(prefix, in: title.trimmingCharacters(in: .whitespaces), with: "")
        for (word, zh) in words { name = name.replacingOccurrences(of: word, with: zh) }
        for (pattern, template) in patterns { name = replace(pattern, in: name, with: template) }
        name = name.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        if name.isEmpty || name.unicodeScalars.contains(where: { (0xAC00...0xD7A3).contains($0.value) }) {
            return title
        }
        if target != "zh-Hans" { name = String(name.map { traditional[$0] ?? $0 }) }
        return name
    }

    private static func replace(_ regex: NSRegularExpression, in text: String, with template: String) -> String {
        regex.stringByReplacingMatches(in: text, range: NSRange(text.startIndex..., in: text), withTemplate: template)
    }
}
