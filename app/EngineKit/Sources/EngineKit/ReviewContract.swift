import CoreGraphics
import Foundation

// Mirrors the review models in `engine/src/kutoon_engine/schemas.py`.

/// `[x0, y0, x1, y1]` in strip pixels (end-exclusive) on the wire.
public struct Box: Codable, Sendable, Hashable {
    public var x0: Double
    public var y0: Double
    public var x1: Double
    public var y1: Double

    public init(x0: Double, y0: Double, x1: Double, y1: Double) {
        self.x0 = x0
        self.y0 = y0
        self.x1 = x1
        self.y1 = y1
    }

    public init(_ rect: CGRect) {
        self.init(x0: rect.minX, y0: rect.minY, x1: rect.maxX, y1: rect.maxY)
    }

    public var rect: CGRect { CGRect(x: x0, y: y0, width: x1 - x0, height: y1 - y0) }

    public init(from decoder: any Decoder) throws {
        var c = try decoder.unkeyedContainer()
        x0 = try c.decode(Double.self)
        y0 = try c.decode(Double.self)
        x1 = try c.decode(Double.self)
        y1 = try c.decode(Double.self)
    }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.unkeyedContainer()
        try c.encode(x0)
        try c.encode(y0)
        try c.encode(x1)
        try c.encode(y1)
    }
}

public struct StripSlice: Codable, Sendable, Equatable {
    public var index: Int
    public var file: String
    public var width: Int
    public var height: Int
    public var scale: Double
    public var offsetY: Int
    public var stripHeight: Int
}

public struct StripLayout: Codable, Sendable, Equatable {
    public var root: String
    public var width: Int
    public var height: Int
    public var slices: [StripSlice]
    public var skipped: [String]
}

public enum RegionKind: String, Codable, Sendable, CaseIterable {
    case bubble, text, sfx
}

public enum RegionOrigin: String, Codable, Sendable {
    case auto, manual
}

public enum ReviewState: String, Codable, Sendable {
    case pending, confirmed
}

public struct ReviewRegion: Codable, Sendable, Hashable, Identifiable {
    public var id: String
    public var kind: RegionKind
    public var origin: RegionOrigin
    public var bubbleBox: Box?
    public var textBox: Box?
    public var score: Double?
    public var review: ReviewState
    public var edited: Bool
    /// Recognized or typed source text (lines joined by "\n").
    public var sourceText: String?
    public var ocrConfidence: Double?
    /// A person corrected the text; OCR never overwrites it.
    public var textEdited: Bool
    /// OCR thinks this is a sound effect; waiting for the reviewer to accept or dismiss.
    public var sfxHint: Bool
    /// Local machine draft (Hy-MT3), input of the polish step.
    public var draftText: String?
    /// The source text the draft was made from; differs from `sourceText` when the draft is stale.
    public var draftSource: String?
    /// A person corrected the draft; re-drafting never overwrites it.
    public var draftEdited: Bool
    /// Final Chinese text (DeepSeek polish or a person); lines are the render lines.
    public var translation: String?
    public var translationEdited: Bool
    /// SFX: the Korean word DeepSeek believes is drawn there.
    public var sfxReading: String?
    /// SFX inferred from context because OCR was unreadable: worth a look.
    public var sfxGuessed: Bool
    /// "gemini": translated at draft time from the picture; polish leaves it as it is.
    public var sfxTranslator: String?
    /// How the original SFX lettering runs ("horizontal" / "vertical" upright stacked / "rotated"
    /// along its slant), as Gemini saw it at draft time; nil: unknown.
    public var sfxDirection: String?
    /// Art style (`ArtStyle.catalog` id) Gemini found closest to the original lettering.
    public var sfxStyle: String?
    /// Erase model a person chose for this region: "nano_banana", or nil for the usual erase.
    public var cleanMethod: String?
    /// Automatic check remark (e.g. a glossary name went missing).
    public var polishNote: String?
    /// DeepSeek's one-line reading of the line: who says it to whom, and what it means.
    public var polishMeaning: String?
    /// Why the polish changed the draft; nil when the draft was kept as is.
    public var polishChange: String?
    /// SFX: Hangul read from the drawing by the handwriting model (a hint for the polish).
    public var sfxRead: String?
    /// SFX: the handwriting model's own reading when snapping to the dictionary changed it.
    public var sfxReadRaw: String?
    /// Manual lettering adjustments from the 译图 view (nil: fully automatic).
    public var typeset: TypesetStyle?

    public init(
        id: String, kind: RegionKind, origin: RegionOrigin, bubbleBox: Box?, textBox: Box?,
        score: Double?, review: ReviewState, edited: Bool,
        sourceText: String? = nil, ocrConfidence: Double? = nil, textEdited: Bool = false, sfxHint: Bool = false,
        draftText: String? = nil, draftSource: String? = nil, draftEdited: Bool = false,
        translation: String? = nil, translationEdited: Bool = false, sfxReading: String? = nil,
        sfxGuessed: Bool = false, polishNote: String? = nil, polishMeaning: String? = nil,
        polishChange: String? = nil, sfxRead: String? = nil, sfxReadRaw: String? = nil,
        typeset: TypesetStyle? = nil
    ) {
        self.id = id
        self.kind = kind
        self.origin = origin
        self.bubbleBox = bubbleBox
        self.textBox = textBox
        self.score = score
        self.review = review
        self.edited = edited
        self.sourceText = sourceText
        self.ocrConfidence = ocrConfidence
        self.textEdited = textEdited
        self.sfxHint = sfxHint
        self.draftText = draftText
        self.draftSource = draftSource
        self.draftEdited = draftEdited
        self.translation = translation
        self.translationEdited = translationEdited
        self.sfxReading = sfxReading
        self.sfxGuessed = sfxGuessed
        self.polishNote = polishNote
        self.polishMeaning = polishMeaning
        self.polishChange = polishChange
        self.sfxRead = sfxRead
        self.sfxReadRaw = sfxReadRaw
        self.typeset = typeset
    }

    /// What a reader would see now: the final translation, else the draft.
    public var displayText: String? { translation ?? draftText }

    /// The draft was made from an older version of the source text.
    public var draftIsStale: Bool { draftText != nil && draftSource != nil && draftSource != sourceText }

    private enum CodingKeys: String, CodingKey {
        case id, kind, origin, bubbleBox, textBox, score, review, edited, sourceText, ocrConfidence, textEdited, sfxHint
        case draftText, draftSource, draftEdited
        case translation, translationEdited, sfxReading, sfxGuessed, sfxTranslator, sfxDirection, sfxStyle, cleanMethod, polishNote, polishMeaning, polishChange, sfxRead, sfxReadRaw, typeset
    }

    /// Tolerates documents written before the OCR fields existed.
    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        kind = try c.decode(RegionKind.self, forKey: .kind)
        origin = try c.decode(RegionOrigin.self, forKey: .origin)
        bubbleBox = try c.decodeIfPresent(Box.self, forKey: .bubbleBox)
        textBox = try c.decodeIfPresent(Box.self, forKey: .textBox)
        score = try c.decodeIfPresent(Double.self, forKey: .score)
        review = try c.decode(ReviewState.self, forKey: .review)
        edited = try c.decode(Bool.self, forKey: .edited)
        sourceText = try c.decodeIfPresent(String.self, forKey: .sourceText)
        ocrConfidence = try c.decodeIfPresent(Double.self, forKey: .ocrConfidence)
        textEdited = try c.decodeIfPresent(Bool.self, forKey: .textEdited) ?? false
        sfxHint = try c.decodeIfPresent(Bool.self, forKey: .sfxHint) ?? false
        draftText = try c.decodeIfPresent(String.self, forKey: .draftText)
        draftSource = try c.decodeIfPresent(String.self, forKey: .draftSource)
        draftEdited = try c.decodeIfPresent(Bool.self, forKey: .draftEdited) ?? false
        translation = try c.decodeIfPresent(String.self, forKey: .translation)
        translationEdited = try c.decodeIfPresent(Bool.self, forKey: .translationEdited) ?? false
        sfxReading = try c.decodeIfPresent(String.self, forKey: .sfxReading)
        sfxGuessed = try c.decodeIfPresent(Bool.self, forKey: .sfxGuessed) ?? false
        sfxTranslator = try c.decodeIfPresent(String.self, forKey: .sfxTranslator)
        cleanMethod = try c.decodeIfPresent(String.self, forKey: .cleanMethod)
        sfxDirection = try c.decodeIfPresent(String.self, forKey: .sfxDirection)
        sfxStyle = try c.decodeIfPresent(String.self, forKey: .sfxStyle)
        polishNote = try c.decodeIfPresent(String.self, forKey: .polishNote)
        polishMeaning = try c.decodeIfPresent(String.self, forKey: .polishMeaning)
        polishChange = try c.decodeIfPresent(String.self, forKey: .polishChange)
        sfxRead = try c.decodeIfPresent(String.self, forKey: .sfxRead)
        sfxReadRaw = try c.decodeIfPresent(String.self, forKey: .sfxReadRaw)
        typeset = try c.decodeIfPresent(TypesetStyle.self, forKey: .typeset)
    }

    /// The box the editor manipulates as "the region": the bubble when present, else the text.
    public var outerBox: Box {
        if kind == .bubble, let bubbleBox { return bubbleBox }
        return textBox ?? bubbleBox ?? Box(x0: 0, y0: 0, x1: 1, y1: 1)
    }

    /// Explicit encoding so optional boxes are sent as `null` (the engine requires the keys).
    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(kind, forKey: .kind)
        try c.encode(origin, forKey: .origin)
        try c.encode(bubbleBox, forKey: .bubbleBox)
        try c.encode(textBox, forKey: .textBox)
        try c.encode(score, forKey: .score)
        try c.encode(review, forKey: .review)
        try c.encode(edited, forKey: .edited)
        try c.encode(sourceText, forKey: .sourceText)
        try c.encode(ocrConfidence, forKey: .ocrConfidence)
        try c.encode(textEdited, forKey: .textEdited)
        try c.encode(sfxHint, forKey: .sfxHint)
        try c.encode(draftText, forKey: .draftText)
        try c.encode(draftSource, forKey: .draftSource)
        try c.encode(draftEdited, forKey: .draftEdited)
        try c.encode(translation, forKey: .translation)
        try c.encode(translationEdited, forKey: .translationEdited)
        try c.encode(sfxReading, forKey: .sfxReading)
        try c.encode(sfxGuessed, forKey: .sfxGuessed)
        try c.encode(sfxTranslator, forKey: .sfxTranslator)
        try c.encode(cleanMethod, forKey: .cleanMethod)
        try c.encode(sfxDirection, forKey: .sfxDirection)
        try c.encode(sfxStyle, forKey: .sfxStyle)
        try c.encode(polishNote, forKey: .polishNote)
        try c.encode(polishMeaning, forKey: .polishMeaning)
        try c.encode(polishChange, forKey: .polishChange)
        try c.encode(sfxRead, forKey: .sfxRead)
        try c.encode(sfxReadRaw, forKey: .sfxReadRaw)
        try c.encode(typeset, forKey: .typeset)
    }
}

public struct DetectionInfo: Codable, Sendable, Equatable {
    public var model: String
    public var normalization: String
    /// ISO 8601 timestamp, kept as text (the engine may send fractional seconds).
    public var ranAt: String
}

public struct ChapterRegions: Codable, Sendable, Equatable {
    public var schemaVersion: Int
    public var revision: Int
    public var layoutHash: String
    public var detection: DetectionInfo?
    public var regions: [ReviewRegion]
    public var suppressed: [Box]
    /// ISO 8601 time the chapter review was finished; nil while it is still open.
    public var reviewedAt: String?
    public var ocr: OcrInfo?
    public var draft: DraftInfo?
    public var polish: PolishInfo?
    public var clean: CleanInfo?
}

public struct CleanInfo: Codable, Sendable, Equatable {
    public var ranAt: String
    public var solid: Int
    public var inpainted: Int
    /// Folder relative to the chapter holding one clean PNG per slice (named after the slice).
    public var folder: String
    /// Brush touch-ups since the last full clean, the last one's time, and how many can be undone.
    public var patches: Int?
    public var patchedAt: String?
    public var undoable: Int?
}

/// One brush stroke in strip pixels.
public struct BrushStroke: Codable, Sendable, Equatable {
    public var points: [[Double]]
    public var radius: Double

    public init(points: [CGPoint], radius: Double) {
        self.points = points.map { [Double($0.x), Double($0.y)] }
        self.radius = radius
    }
}

public enum BrushMode: String, Codable, Sendable, CaseIterable {
    /// Repair the painted area with LaMa (text left over, smudges).
    case inpaint
    /// Put the original pixels back (artwork erased by mistake).
    case restore
    /// Fill the painted area with a chosen colour (a flat background, a leftover stroke).
    case paint
    /// Paint roughly over the letters: the letters found inside are erased (LaMa, colour matched).
    case smart
}

struct CleanPatchRequest: Encodable {
    var path: String
    var mode: BrushMode
    var strokes: [BrushStroke]
    /// `paint`: the colour, `#RRGGBB`.
    var color: String?
    /// `smart`: the letters are translucent (unblend them); nil: decided automatically.
    var translucent: Bool?
}

public struct PolishInfo: Codable, Sendable, Equatable {
    public var model: String
    public var ranAt: String
    public var polished: Int
    public var failed: Int
}

public struct DraftInfo: Codable, Sendable, Equatable {
    public var model: String
    public var ranAt: String
    public var drafted: Int
    public var failed: Int
}

public struct OcrInfo: Codable, Sendable, Equatable {
    public var engine: String
    public var language: String
    public var ranAt: String
    /// Handwriting model that read the SFX, if it ran.
    public var sfxReader: String?
}

public struct ChapterState: Codable, Sendable, Equatable {
    public var layout: StripLayout
    public var regions: ChapterRegions
    public var stale: Bool
}

/// One edit operation; the engine applies a batch of them atomically.
public enum RegionOp: Sendable, Equatable {
    case create(ReviewRegion)
    case update(RegionUpdate)
    case delete(id: String)
}

public struct RegionUpdate: Sendable, Equatable {
    public var id: String
    public var kind: RegionKind?
    public var bubbleBox: Box?
    public var textBox: Box?
    public var clearBubbleBox = false
    public var clearTextBox = false
    public var review: ReviewState?
    public var sourceText: String?
    public var sfxHint: Bool?
    public var draftText: String?
    public var translation: String?
    /// SFX: the Korean a person confirmed for this drawing.
    public var sfxReading: String?
    /// Replaces the manual lettering adjustments; `clearTypeset` goes back to automatic.
    public var typeset: TypesetStyle?
    public var clearTypeset = false

    public init(
        id: String, kind: RegionKind? = nil, bubbleBox: Box? = nil, textBox: Box? = nil,
        clearBubbleBox: Bool = false, clearTextBox: Bool = false, review: ReviewState? = nil,
        sourceText: String? = nil, sfxHint: Bool? = nil, draftText: String? = nil, translation: String? = nil,
        sfxReading: String? = nil, typeset: TypesetStyle? = nil, clearTypeset: Bool = false
    ) {
        self.id = id
        self.kind = kind
        self.bubbleBox = bubbleBox
        self.textBox = textBox
        self.clearBubbleBox = clearBubbleBox
        self.clearTextBox = clearTextBox
        self.review = review
        self.sourceText = sourceText
        self.sfxHint = sfxHint
        self.draftText = draftText
        self.translation = translation
        self.sfxReading = sfxReading
        self.typeset = typeset
        self.clearTypeset = clearTypeset
    }
}

extension RegionOp: Encodable {
    private enum Keys: String, CodingKey {
        case op, region, id, kind, bubbleBox, textBox, clearBubbleBox, clearTextBox, review, sourceText, sfxHint
        case draftText, translation, sfxReading, typeset, clearTypeset
    }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: Keys.self)
        switch self {
        case .create(let region):
            try c.encode("create", forKey: .op)
            try c.encode(region, forKey: .region)
        case .delete(let id):
            try c.encode("delete", forKey: .op)
            try c.encode(id, forKey: .id)
        case .update(let u):
            try c.encode("update", forKey: .op)
            try c.encode(u.id, forKey: .id)
            try c.encodeIfPresent(u.kind, forKey: .kind)
            try c.encodeIfPresent(u.bubbleBox, forKey: .bubbleBox)
            try c.encodeIfPresent(u.textBox, forKey: .textBox)
            if u.clearBubbleBox { try c.encode(true, forKey: .clearBubbleBox) }
            if u.clearTextBox { try c.encode(true, forKey: .clearTextBox) }
            try c.encodeIfPresent(u.review, forKey: .review)
            try c.encodeIfPresent(u.sourceText, forKey: .sourceText)
            try c.encodeIfPresent(u.sfxHint, forKey: .sfxHint)
            try c.encodeIfPresent(u.draftText, forKey: .draftText)
            try c.encodeIfPresent(u.translation, forKey: .translation)
            try c.encodeIfPresent(u.sfxReading, forKey: .sfxReading)
            try c.encodeIfPresent(u.typeset, forKey: .typeset)
            if u.clearTypeset { try c.encode(true, forKey: .clearTypeset) }
        }
    }
}

struct RegionEditRequest: Encodable {
    var path: String
    var baseRevision: Int
    var ops: [RegionOp]
}

struct ChapterReviewRequest: Encodable {
    var path: String
    var baseRevision: Int
    var complete: Bool
}

struct ChapterRequest: Encodable {
    var path: String
}

struct CleanRegionsRequest: Encodable {
    var path: String
    var regionIds: [String]
    var method: String
}

struct ChapterJobRequest: Encodable {
    var path: String
    var regionIds: [String]?
}

public enum JobState: String, Codable, Sendable {
    case queued, running, succeeded, failed

    public var isFinished: Bool { self == .succeeded || self == .failed }
}

public struct JobStatus: Codable, Sendable, Equatable {
    public var id: String
    public var kind: String
    public var path: String
    public var state: JobState
    public var stage: String
    public var done: Int
    public var total: Int
    public var error: ErrorResponse.Body?

    /// 0...1 when the stage reports a total, nil for indeterminate stages.
    public var fraction: Double? { total > 0 ? Double(done) / Double(total) : nil }
}

/// Manual lettering adjustments for one region; every nil field stays automatic.
public struct TypesetStyle: Codable, Sendable, Equatable, Hashable {
    public var font: String?
    /// Strip pixels.
    public var size: Double?
    /// `#RRGGBB`.
    public var color: String?
    /// Fill opacity 0.05…1 (translucent lettering, like the original's grey face over the art).
    public var opacity: Double?
    /// Hand-drawn feel 0…1 (characters turned, scaled and nudged a little); 0 = as the font draws.
    public var jitter: Double?
    /// SFX arrangement set by hand: "horizontal", "vertical" (upright, stacked) or "rotated".
    public var direction: String?
    /// `#RRGGBB` or `none`.
    public var strokeColor: String?
    /// Fraction of the font size.
    public var strokeWidth: Double?
    /// Degrees, clockwise on screen.
    public var rotation: Double?
    public var offsetX: Double?
    public var offsetY: Double?
    /// Line height as a multiple of the size.
    public var lineSpacing: Double?
    /// Wrap width set by hand (strip px, the edge handles): the text re-wrapped to it at its size.
    public var width: Double?
    /// Line breaks fixed by hand: drawn exactly so (no re-wrapping) while the text stays the same.
    public var lines: [String]?

    public init(
        font: String? = nil, size: Double? = nil, color: String? = nil, opacity: Double? = nil,
        direction: String? = nil, jitter: Double? = nil, strokeColor: String? = nil, strokeWidth: Double? = nil, rotation: Double? = nil, offsetX: Double? = nil,
        offsetY: Double? = nil, lineSpacing: Double? = nil, width: Double? = nil, lines: [String]? = nil
    ) {
        self.font = font
        self.size = size
        self.color = color
        self.opacity = opacity
        self.direction = direction
        self.jitter = jitter
        self.strokeColor = strokeColor
        self.strokeWidth = strokeWidth
        self.rotation = rotation
        self.offsetX = offsetX
        self.offsetY = offsetY
        self.lineSpacing = lineSpacing
        self.width = width
        self.lines = lines
    }

    public var isEmpty: Bool { self == TypesetStyle() }

    /// The fixed lines, when they still spell `text` (ignoring spaces and line breaks): edited text
    /// is laid out afresh rather than forced into stale lines.
    public func fixedLines(for text: String) -> [String]? {
        guard let lines, !lines.isEmpty else { return nil }
        let squash = { (s: String) in s.filter { !$0.isWhitespace } }
        guard squash(lines.joined()) == squash(text) else { return nil }
        // Lines frozen before the text's own breaks were kept (2화 #62: 打击2. on one line) run two
        // of its paragraphs together: no longer valid, the layout follows the text again.
        var ends = Set<Int>()
        var count = 0
        for line in lines {
            count += squash(line).count
            ends.insert(count)
        }
        count = 0
        for paragraph in text.split(separator: "\n", omittingEmptySubsequences: true) {
            count += squash(String(paragraph)).count
            if !ends.contains(count) { return nil }
        }
        return lines
    }

    /// `#RRGGBB` → colour.
    public static func color(_ hex: String?) -> CGColor? {
        guard let hex, hex.count == 7, hex.hasPrefix("#"), let v = UInt32(hex.dropFirst(), radix: 16) else { return nil }
        return CGColor(
            srgbRed: CGFloat((v >> 16) & 0xFF) / 255, green: CGFloat((v >> 8) & 0xFF) / 255,
            blue: CGFloat(v & 0xFF) / 255, alpha: 1
        )
    }

    /// Colour → `#RRGGBB` (sRGB).
    public static func hex(_ color: CGColor) -> String {
        let c = color.converted(to: CGColorSpace(name: CGColorSpace.sRGB)!, intent: .defaultIntent, options: nil) ?? color
        let comps = c.components ?? [0, 0, 0]
        let rgb = comps.count >= 3 ? Array(comps.prefix(3)) : [comps[0], comps[0], comps[0]]
        return String(format: "#%02X%02X%02X", Int(rgb[0] * 255 + 0.5), Int(rgb[1] * 255 + 0.5), Int(rgb[2] * 255 + 0.5))
    }
}

struct DetectRequest: Encodable {
    var path: String
    var restoreDeleted: Bool
}

// MARK: Optional components (models)

/// A downloadable model: core ones the workflow needs, optional ones installed from Settings.
public struct ComponentInfo: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var title: String
    public var description: String
    public var license: String
    /// Bytes to download.
    public var size: Int
    public var installed: Bool
    public var optional: Bool
    /// Runs on this computer's platform.
    public var supported: Bool
}

public struct ModelsState: Codable, Sendable, Equatable {
    public var models: [ComponentInfo]
}

struct ModelRequest: Encodable {
    var id: String
}

/// This computer and the tier recommended for it (`GET /system/hardware`); the user decides.
public struct HardwareState: Codable, Sendable, Equatable {
    public struct Gpu: Codable, Sendable, Equatable {
        public var name: String
        public var memoryGb: Double
        public var kind: String
    }

    public var os: String
    public var arch: String
    public var cpu: String
    public var memoryGb: Double
    public var gpu: Gpu?
    /// "high" | "standard" | "light"
    public var tier: String
    public var reasons: [String]
    public var localDraft: Bool
    public var localRedraw: Bool
    /// Component id of the recommended local draft model (nil: DeepSeek translates directly).
    public var draftModel: String?
}
