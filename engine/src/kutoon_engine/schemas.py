"""Wire contract between the engine and the Swift app.

Every model here is exported to `shared/schema/` (see `kutoon_engine.schema_export`)
and mirrored by a `Codable` type in the app. Field names are camelCase on the wire.
"""

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel


class WireModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        # What the engine sends always carries every field: the exported schema says so.
        json_schema_serialization_defaults_required=True,
    )


class EngineStatus(StrEnum):
    STARTING = "starting"  # process is up, models still loading / warming up
    READY = "ready"  # every resident model is warmed up; jobs are accepted


class ModelState(StrEnum):
    UNLOADED = "unloaded"
    LOADING = "loading"
    WARMING_UP = "warmingUp"
    READY = "ready"
    FAILED = "failed"


class ModelInfo(WireModel):
    name: str = Field(description="Stable model identifier, e.g. 'hy-mt2-7b-8bit'.")
    device: str = Field(description="Execution device: 'mlx', 'mps', 'cpu' or 'coreml'.")
    state: ModelState


class MemoryInfo(WireModel):
    rss_bytes: int = Field(ge=0, description="Resident memory of the engine process.")
    system_total_bytes: int = Field(ge=0)
    system_available_bytes: int = Field(ge=0)


class HealthResponse(WireModel):
    status: EngineStatus
    version: str
    api_version: int = Field(ge=1)
    pid: int
    uptime_seconds: float = Field(ge=0)
    models: list[ModelInfo]
    memory: MemoryInfo


class ErrorCode(StrEnum):
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN_HOST = "forbiddenHost"
    NOT_FOUND = "notFound"
    INVALID_REQUEST = "invalidRequest"
    NO_IMAGES = "noImages"
    CONFLICT = "conflict"  # baseRevision is stale: reload and re-apply
    REVIEW_REQUIRED = "reviewRequired"  # finish the chapter review first
    UNSUPPORTED = "unsupported"  # e.g. Apple Vision on a non-macOS host
    NOT_CONFIGURED = "notConfigured"  # e.g. no DeepSeek API key
    UPSTREAM = "upstream"  # a model service failed (DeepSeek overloaded, omlx down)
    BLOCKED = "blocked"  # safety: the chapter was flagged and will not be translated
    BUSY = "busy"  # another job is already running for this chapter
    CANCELLED = "cancelled"  # stopped by the user: nothing of this run was saved
    INTERNAL = "internal"


class ErrorBody(WireModel):
    code: ErrorCode
    message: str
    retryable: bool = False


class ErrorResponse(WireModel):
    error: ErrorBody


class StripLayoutRequest(WireModel):
    path: str = Field(description="Absolute path of a chapter folder (slices) or a single image file.")


class StripSlice(WireModel):
    """One source image placed on the virtual strip.

    Strip coordinates are in the strip's common width; a slice whose native
    width differs is scaled by `scale` (strip px = native px * scale).
    """

    index: int = Field(ge=0)
    file: str = Field(description="File name relative to the chapter folder.")
    width: int = Field(ge=1, description="Native pixel width.")
    height: int = Field(ge=1, description="Native pixel height.")
    scale: float = Field(gt=0)
    offset_y: int = Field(ge=0, description="Top edge on the strip, in strip pixels.")
    strip_height: int = Field(ge=1, description="Height on the strip, in strip pixels.")


class StripLayout(WireModel):
    """A chapter of webtoon slices stacked top to bottom into one virtual strip."""

    root: str = Field(description="Absolute chapter folder.")
    width: int = Field(ge=1, description="Common strip width in pixels.")
    height: int = Field(ge=1, description="Total strip height in pixels.")
    slices: list[StripSlice]
    skipped: list[str] = Field(description="Files that looked like images but could not be read.")


# -- region review ------------------------------------------------------------------

#: (x0, y0, x1, y1) in strip pixels, end-exclusive.
Box = Annotated[list[float], Field(min_length=4, max_length=4)]

#: A region's box turned or distorted: its corners top-left, top-right, bottom-right, bottom-left as
#: [x, y] in strip pixels.
Quad = Annotated[list[Annotated[list[float], Field(min_length=2, max_length=2)]], Field(min_length=4, max_length=4)]


class RegionKind(StrEnum):
    BUBBLE = "bubble"  # speech bubble: dialogue
    TEXT = "text"  # text outside bubbles: narration, captions
    SFX = "sfx"  # sound effects: tagged now, translated in a later milestone


class Glyphs(StrEnum):
    """How the text is drawn, which decides how it is read (apart from its kind, which decides its
    style): print is read by the text OCR, drawn (hand-lettered, stylised) by the handwriting
    model or Gemini / Qwen."""

    PRINT = "print"
    DRAWN = "drawn"


class TranslateFrom(StrEnum):
    """A drawn SFX's translation: from its source text, or from the picture by Gemini or Qwen
    (picture: the service chosen in the settings)."""

    TEXT = "text"
    PICTURE = "picture"
    GEMINI = "gemini"
    QWEN = "qwen"


class RegionOrigin(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class ReviewState(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"


#: How SFX lettering runs: a level line, upright characters stacked downwards, or the whole line
#: turned along the original's slant (作品W2 1화 쾅탕탕탕 at 81°).
SfxDirection = Literal["horizontal", "vertical", "rotated"]


class TypesetStyle(WireModel):
    """Manual lettering adjustments for one region (set in the 译图 view); unset fields stay automatic."""

    font: str | None = Field(None, max_length=120, description="PostScript font name.")
    size: float | None = Field(None, ge=4, le=600, description="Font size in strip pixels.")
    color: str | None = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$", description="Fill colour.")
    opacity: float | None = Field(None, ge=0.05, le=1, description="Fill opacity (translucent lettering).")
    direction: SfxDirection | None = Field(
        None,
        description="Set by hand: an SFX's arrangement (overrides sfx_direction); a dialogue or caption's "
        "writing (horizontal 横排 / vertical 竖排, overriding the work's).",
    )
    jitter: float | None = Field(None, ge=0, le=1, description="Hand-drawn feel: characters turned/scaled a little.")
    stroke_color: str | None = Field(None, pattern=r"^(#[0-9A-Fa-f]{6}|none)$", description="Outline colour or none.")
    stroke_width: float | None = Field(None, ge=0, le=0.5, description="Outline width as a fraction of the size.")
    rotation: float | None = Field(None, ge=-180, le=180, description="Degrees, clockwise on screen.")
    offset_x: float | None = Field(None, ge=-5000, le=5000, description="Text moved right, strip pixels.")
    offset_y: float | None = Field(None, ge=-5000, le=5000, description="Text moved down, strip pixels.")
    line_spacing: float | None = Field(None, ge=0.6, le=3, description="Line height as a multiple of the size.")
    width: float | None = Field(
        None, ge=4, le=5000, description="Wrap width set by hand (strip px): the text re-wrapped to it at its size."
    )
    lines: list[str] | None = Field(
        None,
        max_length=60,
        description="Line breaks fixed by hand (drawn exactly so, no re-wrapping); dropped when the text changes.",
    )


class ReviewRegion(WireModel):
    id: str = Field(min_length=1, max_length=64, description="Stable id; clients may choose it (undo of delete).")
    kind: RegionKind
    origin: RegionOrigin
    bubble_box: Box | None = Field(description="Bubble outline box; required for kind=bubble unless unknown.")
    text_box: Box | None = Field(description="Text box; null for a bubble whose text was not detected.")
    score: float | None = Field(description="Detector confidence; null for manual regions.")
    review: ReviewState = ReviewState.PENDING
    edited: bool = Field(False, description="An auto region the user changed: never replaced by re-detection.")
    source_text: str | None = Field(None, description="Recognized (or typed) source text; lines joined by \\n.")
    ocr_confidence: float | None = Field(None, description="Lowest line confidence from OCR; null if typed or not run.")
    text_edited: bool = Field(False, description="A person corrected the source text: OCR never overwrites it.")
    glyphs: Glyphs | None = Field(
        None, description="Print or drawn: set by OCR (null before it ran), or by a person (glyphs_edited)."
    )
    glyphs_edited: bool = Field(False, description="A person set the glyphs: OCR reads the region that way.")
    translate_from: TranslateFrom | None = Field(
        None,
        description="A drawn SFX: from the picture or from the source text; null = the text (or the picture "
        "when it was translated so before).",
    )
    sfx_hint: bool = Field(
        False,
        description="OCR suggests this region is a sound effect; pending a decision (it letters as its kind).",
    )
    sfx_hint_reason: Literal["short", "unread"] | None = Field(
        None, description="Why: short = free text with ≤4 syllables read; unread = a bubble with nothing read."
    )
    draft_text: str | None = Field(None, description="Local machine draft (Hy-MT2), input of the polish step.")
    draft_source: str | None = Field(None, description="Source text the draft was made from (stale if it changed).")
    draft_edited: bool = Field(False, description="A person corrected the draft: re-drafting never overwrites it.")
    translation: str | None = Field(
        None, description="Final Chinese text (DeepSeek polish or a person); lines = render lines."
    )
    translation_edited: bool = Field(
        False, description="A person wrote or corrected it: polishing never overwrites it."
    )
    sfx_reading: str | None = Field(None, description="SFX: the Korean word DeepSeek believes is drawn there.")
    sfx_guessed: bool = Field(
        False, description="SFX translation inferred from context (OCR unreadable): worth a look."
    )
    sfx_direction: SfxDirection | None = Field(
        None, description="How the original SFX lettering runs (Gemini at draft time); null: unknown."
    )
    sfx_style: str | None = Field(
        None, max_length=40, description="Art style id closest to the original SFX lettering (Gemini); null: unknown."
    )
    clean_method: Literal["auto", "nano_banana", "glow"] | None = Field(
        None, description="How 去字 erases this region: null/auto the usual cascade; nano_banana the image model."
    )
    sfx_translator: str | None = Field(
        None,
        description="Who translated this SFX at draft time ('gemini': from the picture); polish keeps it.",
    )
    polish_note: str | None = Field(None, description="Automatic check remark (e.g. a glossary name went missing).")
    polish_meaning: str | None = Field(
        None, description="DeepSeek's one-line reading: who says it to whom, what it means."
    )
    sfx_read: str | None = Field(
        None,
        description="SFX: Hangul read from the drawing (handwriting model, snapped to the SFX dictionary when close).",
    )
    sfx_read_raw: str | None = Field(
        None, description="SFX: the handwriting model's own reading, when snapping changed it."
    )
    typeset: TypesetStyle | None = Field(None, description="Manual lettering adjustments (font, size, colour…).")
    style: str | None = Field(None, max_length=40, description="Lettering style id; null: its kind's default.")
    polish_change: str | None = Field(
        None, description="Why the polish changed the draft (None: the draft was kept as is)."
    )
    quad: Quad | None = Field(
        None,
        description="The region's box (the bubble's for a bubble) turned or distorted by hand; that box is "
        "its bounding rectangle. Text is lettered along it and only its inside is erased.",
    )


class DetectionInfo(WireModel):
    model: str
    normalization: str
    ran_at: datetime


class OcrInfo(WireModel):
    engine: str
    language: str
    ran_at: datetime
    sfx_reader: str | None = Field(None, description="Handwriting model that read the SFX, if it ran.")


class CleanInfo(WireModel):
    ran_at: datetime
    solid: int = Field(ge=0, description="Regions erased by filling the bubble colour.")
    inpainted: int = Field(ge=0, description="Regions repaired with LaMa.")
    folder: str = Field(description="Folder (relative to the chapter) holding one clean image per slice.")
    patches: int = Field(0, ge=0, description="Brush touch-ups applied since the last full clean.")
    patched_at: datetime | None = Field(None, description="Last brush touch-up (or undo).")
    undoable: int = Field(0, ge=0, description="Touch-ups that can still be undone.")


class PolishInfo(WireModel):
    model: str
    ran_at: datetime
    polished: int = Field(ge=0)
    failed: int = Field(ge=0)


class DraftInfo(WireModel):
    model: str
    ran_at: datetime
    drafted: int = Field(ge=0)
    failed: int = Field(ge=0)


class ChapterRegions(WireModel):
    """`<chapter>/.comic_translate/regions.json`; regions are kept in reading order."""

    schema_version: Literal[1] = 1
    revision: int = Field(ge=0, description="Incremented on every write; edits must send it back.")
    layout_hash: str = Field(description="Fingerprint of the slice files; a mismatch means the chapter changed.")
    detection: DetectionInfo | None
    regions: list[ReviewRegion]
    suppressed: list[Box] = Field(description="Boxes of auto regions the user deleted; re-detection skips them.")
    reviewed_at: datetime | None = Field(
        None, description="Set when a person finished reviewing the whole chapter; cleared if new regions appear."
    )
    ocr: OcrInfo | None = None
    draft: DraftInfo | None = None
    polish: PolishInfo | None = None
    clean: CleanInfo | None = None


class ChapterRequest(WireModel):
    path: str = Field(description="Absolute chapter folder.")


class DetectRequest(ChapterRequest):
    restore_deleted: bool = Field(
        False, description="Forget the boxes the user deleted first, so detection may bring them back."
    )


class ReplaceRule(WireModel):
    """A find/replace applied to final translations (e.g. a catchphrase the user always renders one way)."""

    find: str = Field(min_length=1, max_length=200)
    replace: str = Field("", max_length=200)
    regex: bool = False
    enabled: bool = True

    @model_validator(mode="after")
    def _valid_pattern(self):
        if self.regex:
            try:
                re.compile(self.find)
            except re.error as exc:
                raise ValueError(f"正则表达式有误：{self.find}（{exc}）") from None
        return self


class SeriesRules(WireModel):
    """`<series>/.comic_translate/rules.json`: replacement rules of one work, shared by its chapters."""

    schema_version: int = 1
    revision: int = 0
    rules: list[ReplaceRule] = Field(default_factory=list, max_length=500)


class RulesEditRequest(ChapterRequest):
    base_revision: int = Field(ge=0)
    rules: list[ReplaceRule] = Field(max_length=500, description="The whole new list (order matters).")


class BrushStroke(WireModel):
    points: list[Annotated[list[float], Field(min_length=2, max_length=2)]] = Field(min_length=1, max_length=5000)
    radius: float = Field(ge=1, le=400, description="Brush radius in strip pixels.")


class CleanPatchRequest(ChapterRequest):
    mode: Literal["inpaint", "restore", "paint", "smart"] = Field(
        description="inpaint: repair the painted area with LaMa; restore: put the original pixels back; "
        "paint: fill it with `color`; smart: erase the letters found inside the painted area."
    )
    strokes: list[BrushStroke] = Field(min_length=1, max_length=200)
    color: str | None = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$", description="paint: the colour, #RRGGBB.")
    translucent: bool | None = Field(
        None, description="smart: the letters are translucent (unblend them); null: decided automatically."
    )

    @model_validator(mode="after")
    def _paint_needs_a_color(self) -> "CleanPatchRequest":
        if self.mode == "paint" and self.color is None:
            raise ValueError("paint needs a color")
        return self


class CleanRegionsRequest(ChapterRequest):
    region_ids: list[str] = Field(min_length=1, max_length=500)
    method: Literal["auto", "nano_banana", "glow"] = Field(description="How these regions are erased from now on.")


class CategoryDefaults(WireModel):
    """Lettering defaults of one kind of text in a work; unset fields keep the built-in automatic values."""

    size_ratio: float | None = Field(
        None, ge=0.01, le=0.2, description="Dialogue: largest size, as a share of the page width."
    )
    stroke_color: str | None = Field(None, pattern=r"^(#[0-9A-Fa-f]{6}|none)$")
    stroke_width: float | None = Field(None, ge=0, le=0.5, description="Fraction of the font size.")
    line_spacing: float | None = Field(None, ge=0.6, le=3)


HEX_OR_NONE = r"^(#[0-9A-Fa-f]{6}|none)$"


class LetterStyle(WireModel):
    """A named lettering style of a work (对白, 喊叫, 动作拟声词…). Regions use one (their kind's
    default unless set); unset fields stay automatic; a region's own adjustments win."""

    id: str = Field(pattern=r"^[a-z0-9-]{1,40}$")
    name: str = Field(min_length=1, max_length=20)
    font: str | None = Field(None, max_length=120, description="PostScript name; null: the built-in face.")
    size_mode: Literal["auto", "fixed"] = Field("auto", description="auto: from the original lettering; fixed.")
    size_max: float | None = Field(None, ge=0.01, le=0.4, description="auto: largest size, share of page width.")
    size_min: float | None = Field(None, ge=0.005, le=0.2, description="auto: smallest size, share of page width.")
    size_fixed: float | None = Field(None, ge=0.005, le=0.4, description="fixed: the size, share of page width.")
    color: str | None = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$")
    stroke_color: str | None = Field(None, pattern=HEX_OR_NONE)
    stroke_width: float | None = Field(None, ge=0, le=0.5, description="Fraction of the font size.")
    line_spacing: float | None = Field(None, ge=0.6, le=3)
    align: Literal["center", "left", "right"] | None = None
    art_mode: Literal["auto", "fixed"] = Field(
        "auto", description="SFX: auto picks an art style matching the original; fixed always uses `font`."
    )
    arts: list[str] | None = Field(None, max_length=40, description="SFX: art styles auto may pick (null: all).")
    jitter: float | None = Field(None, ge=0, le=1, description="Hand-drawn feel.")


class LetteringRules(WireModel):
    """How a work writes punctuation, and which style each kind of region starts with."""

    ellipsis: Literal["auto", "……", "…", "···"] = Field(
        "auto", description="auto: …… in captions, one … in bubbles (as scanlations do)."
    )
    marks: Literal["half", "full", "keep"] = Field("half", description="Runs of ?! (half-width), ？！, or as typed.")
    quotes: Literal["keep", "corner", "curly"] = "keep"
    tilde: Literal["keep", "full", "half"] = "keep"
    period: Literal["keep", "drop"] = Field("keep", description="drop: no 。 at the end of a bubble.")
    dialogue_style: str = "dialogue"
    caption_style: str = "caption"
    sfx_style: str = "sfx"
    sfx_soft_style: str = "sfx-soft"


class TypesetDefaults(WireModel):
    """Work-wide lettering: the style sheet and its rules (and the older per-kind values, which a
    style's own values win over). A region's own adjustments win over all of these."""

    dialogue: CategoryDefaults = Field(default_factory=CategoryDefaults)
    sfx: CategoryDefaults = Field(default_factory=CategoryDefaults)
    caption: CategoryDefaults = Field(default_factory=CategoryDefaults)
    styles: list[LetterStyle] = Field(
        default_factory=list, max_length=60, description="The style sheet; empty: the built-in styles."
    )
    rules: LetteringRules = Field(default_factory=LetteringRules)
    writing: Literal["auto", "horizontal", "vertical"] | None = Field(
        None,
        description="Dialogue and captions: 横排, 竖排, or auto (竖排 in tall boxes); null: by the comic's "
        "language (auto for Japanese, else horizontal).",
    )


class WorkSettings(WireModel):
    """`<series>/.comic_translate/work.json`: languages and lettering defaults of one work."""

    schema_version: int = 1
    revision: int = 0
    source_language: str = Field("ko", description="Language of the comic (ko, ja, en, zh).")
    target_language: str = Field("zh-Hans", description="zh-Hans, zh-Hant, zh-TW or zh-HK.")
    typeset_defaults: TypesetDefaults = Field(default_factory=TypesetDefaults)
    workflow: Literal["ai", "manual"] = Field(
        "ai",
        description="ai: OCR, terms, draft and polish before the erase; manual: a person translates from the "
        "original, so only detection, review, the erase (every box) and the export.",
    )


class LanguageOption(WireModel):
    code: str
    name: str
    supported: bool
    ai: bool = Field(True, description="The AI steps handle it; else the work is translated by hand.")


class WorkSettingsState(WireModel):
    settings: WorkSettings
    saved: bool = Field(description="False: nothing stored yet for this work (defaults shown).")
    sources: list[LanguageOption]
    targets: list[LanguageOption]


class WorkSettingsEditRequest(ChapterRequest):
    base_revision: int = Field(ge=0)
    source_language: str
    target_language: str
    workflow: Literal["ai", "manual"] | None = Field(None, description="Omitted: unchanged.")


class TypesetDefaultsEditRequest(ChapterRequest):
    base_revision: int = Field(ge=0)
    typeset_defaults: TypesetDefaults


class ConvertRequest(WireModel):
    texts: list[str] = Field(max_length=1000)
    target_language: str


class ChapterConvertRequest(ChapterRequest):
    target_language: str


class ConvertResponse(WireModel):
    texts: list[str]


class ChapterSummary(WireModel):
    """Where one chapter of a work stands (read from its files, no image decoding)."""

    path: str = Field(description="Chapter folder holding the slices (…/第01话 or …/第01话/raw).")
    key: str
    title: str
    export_name: str = Field(description="Its folder under 译图 (translated name, e.g. 1_1화 → 第1话).")
    images: int
    detected: bool
    regions: int
    reviewed: bool
    ocr: bool
    glossary: bool = Field(description="Characters/terms extracted (also the minors check).")
    minor_hit: bool
    draft: bool
    polish: bool
    clean: bool
    exported_at: datetime | None
    pending_sfx: int = Field(description="SFX still needing a person (guessed, untranslated, flagged).")


class SeriesState(WireModel):
    series_root: str
    title: str
    chapters: list[ChapterSummary]


class SeriesRequest(WireModel):
    path: str = Field(description="The work's folder, or any chapter folder inside it.")


class ChapterJobRequest(ChapterRequest):
    region_ids: list[str] | None = Field(
        None,
        max_length=500,
        description="Only these regions (re-translate one sentence). They are redone even if a person edited them.",
    )


class ChapterState(WireModel):
    layout: StripLayout
    regions: ChapterRegions
    stale: bool = Field(description="Slices changed since the regions were saved.")


class RegionCreate(WireModel):
    op: Literal["create"] = "create"
    region: ReviewRegion


class RegionUpdate(WireModel):
    """Only the fields that are present are changed."""

    op: Literal["update"] = "update"
    id: str
    kind: RegionKind | None = None
    bubble_box: Box | None = None
    text_box: Box | None = None
    clear_bubble_box: bool = False
    clear_text_box: bool = False
    review: ReviewState | None = None
    source_text: str | None = Field(None, description="Corrected source text; marks the region text_edited.")
    sfx_hint: bool | None = Field(None, description="False dismisses an SFX suggestion.")
    draft_text: str | None = Field(None, description="Corrected draft; marks the region draft_edited.")
    translation: str | None = Field(None, description="Corrected final translation; marks translation_edited.")
    sfx_reading: str | None = Field(None, description="SFX: the Korean a person confirmed for this drawing.")
    sfx_confirmed: bool = Field(False, description="SFX: a person checked the guessed translation and keeps it.")
    glyphs: Glyphs | None = Field(None, description="Print or drawn, set by a person (the next OCR reads it so).")
    translate_from: TranslateFrom | None = Field(None, description="A drawn SFX: from the picture or the text.")
    typeset: TypesetStyle | None = Field(None, description="Replaces the region's manual lettering adjustments.")
    clear_typeset: bool = Field(False, description="Back to fully automatic lettering.")
    style: str | None = Field(None, max_length=40, description="Lettering style id.")
    clear_style: bool = Field(False, description="Back to its kind's default style.")
    quad: Quad | None = Field(None, description="The box turned or distorted (its bounding box becomes the box).")
    clear_quad: bool = Field(False, description="Back to an upright rectangle (the bounding box).")


# -- SFX dictionary (per language) ---------------------------------------------------


class SfxOrigin(StrEnum):
    BUILTIN = "builtin"  # shipped with the engine
    USER = "user"  # entered or confirmed by the user (wins over builtin)


class SfxEntry(WireModel):
    ko: str = Field(min_length=1, max_length=40, description="The SFX as written (in the source language).")
    zh: str = Field(min_length=1, max_length=40, description="Chinese rendering used on the page.")
    meaning: str = Field("", max_length=60, description="What the sound is (helps choosing).")
    origin: SfxOrigin = SfxOrigin.USER


class SfxKey(WireModel):
    ko: str
    zh: str


class SfxUserFile(WireModel):
    """`<user data>/sfx/<language>.json`: the user's renderings (latest last) and hidden built-in ones.

    One SFX may have several renderings (하아 → 哈啊 / 呻吟……); each (ko, zh) pair is an entry.
    """

    schema_version: int = 2
    language: str
    revision: int = 0
    entries: list[SfxEntry] = Field(default_factory=list)
    hidden: list[SfxKey] = Field(default_factory=list, description="Built-in renderings the user removed.")


class SfxDictionaryState(WireModel):
    language: str
    revision: int = Field(description="Revision of the user's entries (for optimistic locking).")
    entries: list[SfxEntry] = Field(
        description="One entry per (ko, zh) rendering: the user's (most recent first), then built-in ones."
    )


class SfxUpsert(WireModel):
    op: Literal["upsert"] = "upsert"
    ko: str = Field(min_length=1, max_length=40)
    zh: str = Field(min_length=1, max_length=40)
    meaning: str = Field("", max_length=60)


class SfxDelete(WireModel):
    op: Literal["delete"] = "delete"
    ko: str = Field(min_length=1, max_length=40)
    zh: str | None = Field(None, max_length=40, description="The rendering to remove; omitted: all of this SFX.")


SfxOp = Annotated[SfxUpsert | SfxDelete, Field(discriminator="op")]


class SfxDictionaryRequest(WireModel):
    language: str = Field("ko", pattern=r"^[a-z]{2}$")


class SfxEditRequest(WireModel):
    language: str = Field("ko", pattern=r"^[a-z]{2}$")
    base_revision: int = Field(ge=0)
    ops: list[SfxOp] = Field(min_length=1, max_length=200)


class RegionDelete(WireModel):
    op: Literal["delete"] = "delete"
    id: str


RegionOp = Annotated[RegionCreate | RegionUpdate | RegionDelete, Field(discriminator="op")]


class RegionEditRequest(WireModel):
    path: str
    base_revision: int = Field(ge=0)
    ops: list[RegionOp] = Field(min_length=1, max_length=500)


# -- glossary (per series) -----------------------------------------------------------


class Gender(StrEnum):
    MALE = "m"
    FEMALE = "f"
    UNKNOWN = "unknown"


class GlossaryAlias(WireModel):
    ko: str
    zh: str


class GlossaryCharacter(WireModel):
    id: str
    ko: str = Field(description="Canonical Korean name as written in the comic.")
    zh: str = Field(description="Chinese name used in every translation.")
    gender: Gender = Gender.UNKNOWN
    role: str = ""
    aliases: list[GlossaryAlias] = Field(default_factory=list)
    first_chapter: str = ""
    locked: bool = Field(False, description="A person edited this entry: extraction never changes it.")


class TermType(StrEnum):
    PLACE = "place"
    ORG = "org"
    ITEM = "item"
    TITLE = "title"
    OTHER = "other"


class GlossaryTerm(WireModel):
    id: str
    ko: str
    zh: str
    type: TermType = TermType.OTHER
    first_chapter: str = ""
    locked: bool = False


class GlossaryAddress(WireModel):
    """How one character addresses another in speech (Korean honorifics and kinship terms)."""

    id: str
    from_id: str
    to_id: str
    ko: str = Field(description="The word used, e.g. 오빠, 미도 씨, 사장님.")
    zh: str = Field(description="Natural Chinese for it, e.g. 哥哥, 美度小姐, 老板.")
    locked: bool = False


class MinorFlag(StrEnum):
    NONE = "none"
    HIT = "hit"


class ChapterCheck(WireModel):
    """Per-chapter extraction record, including the minors safety check."""

    extracted_at: datetime
    minor: MinorFlag = MinorFlag.NONE
    minor_who: str = ""
    minor_evidence: str = ""


class Glossary(WireModel):
    """`<series>/.comic_translate/glossary.json`: names and terms shared by every chapter of a series."""

    schema_version: Literal[1] = 1
    revision: int = Field(0, ge=0)
    characters: list[GlossaryCharacter] = Field(default_factory=list)
    terms: list[GlossaryTerm] = Field(default_factory=list)
    addresses: list[GlossaryAddress] = Field(default_factory=list)
    chapters: dict[str, ChapterCheck] = Field(default_factory=dict, description="Keyed by chapter path in the series.")


class GlossaryState(WireModel):
    series_root: str
    chapter_key: str
    glossary: Glossary


class GlossaryEntryKind(StrEnum):
    CHARACTER = "character"
    TERM = "term"
    ADDRESS = "address"


class GlossaryUpsert(WireModel):
    """Create or replace one entry (send the whole entry); marks it locked."""

    op: Literal["upsert"] = "upsert"
    kind: GlossaryEntryKind
    character: GlossaryCharacter | None = None
    term: GlossaryTerm | None = None
    address: GlossaryAddress | None = None


class GlossaryDelete(WireModel):
    op: Literal["delete"] = "delete"
    kind: GlossaryEntryKind
    id: str


GlossaryOp = Annotated[GlossaryUpsert | GlossaryDelete, Field(discriminator="op")]


class GlossaryEditRequest(WireModel):
    path: str = Field(description="Any chapter folder of the series.")
    base_revision: int = Field(ge=0)
    ops: list[GlossaryOp] = Field(min_length=1, max_length=200)


class ChapterReviewRequest(WireModel):
    """Mark the chapter reviewed (every region becomes human-approved) or reopen it."""

    path: str
    base_revision: int = Field(ge=0)
    complete: bool


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobStatus(WireModel):
    id: str
    kind: Literal["detect", "ocr", "glossary", "draft", "polish", "clean", "patch", "install", "attach", "export"]
    path: str
    state: JobState
    stage: str = Field(description="Human-readable current stage key, e.g. 'loadModel', 'detect', 'save'.")
    done: int = Field(ge=0)
    total: int = Field(ge=0)
    error: ErrorBody | None = None


#: Models exported to JSON Schema, keyed by file stem.
class LetteringFonts(WireModel):
    """PostScript names of the faces for dialogue, action SFX and soft SFX."""

    dialogue: str = Field("PingFangSC-Regular", max_length=120)
    sfx: str = Field("STKaitiSC-Black", max_length=120)
    sfx_soft: str = Field("HanziPenSC-W5", max_length=120)


class LetteringRequest(ChapterRequest):
    """Where the texts of one slice are lettered (for the editor's handles)."""

    index: int = Field(ge=0)
    regions: list[ReviewRegion] | None = Field(None, max_length=2000, description="Unsaved regions, as for render.")
    fonts: LetteringFonts = Field(default_factory=LetteringFonts)


class LetteringBox(WireModel):
    """One lettered text, in strip pixels."""

    id: str
    center_x: float
    center_y: float
    width: float = Field(description="Width of the block of lines (before turning).")
    height: float = Field(description="Height of the block of lines (before turning).")
    font_size: float
    lines: list[str]
    rotation: float = Field(description="Degrees, clockwise on screen.")
    font: str = Field("", description="PostScript name of the face drawn.")
    color: str = Field("", description="Fill colour drawn (#RRGGBB).")
    opacity: float = Field(1.0, description="Fill opacity drawn.")
    stroke_color: str | None = Field(None, description="Outline colour drawn (#RRGGBB), or null for none.")
    stroke_width: float = Field(0.0, description="Outline width drawn, as a fraction of the size.")
    line_spacing: float = Field(0.0, description="Line height drawn, as a multiple of the size.")
    frame_angle: float = Field(
        0.0, description="Degrees the region's box is turned (a turned or distorted box); included in rotation."
    )
    vertical: bool = Field(False, description="竖排: lines are columns (width: the columns, height: the longest).")


class LetteringState(WireModel):
    items: list[LetteringBox]


class RenderRequest(ChapterRequest):
    """A translated preview of one slice (or a band of its native rows), as JPEG."""

    index: int = Field(ge=0, description="Slice index in the strip layout.")
    rows: list[int] | None = Field(None, min_length=2, max_length=2, description="Native rows [top, bottom).")
    regions: list[ReviewRegion] | None = Field(
        None, max_length=2000, description="Unsaved regions to letter instead of the saved ones (a drag in progress)."
    )
    fonts: LetteringFonts = Field(default_factory=LetteringFonts)


class ExportRequest(ChapterRequest):
    """Render every page with its translations into `<series>/译图/<chapter>/`."""

    format: Literal["jpg", "png", "webp"] = "jpg"
    quality: int = Field(92, ge=50, le=100, description="JPEG/WebP quality.")
    fonts: LetteringFonts = Field(default_factory=LetteringFonts)
    watermark: bool = Field(True, description="Draw the 咕咚汉化 mark over the bottom of each page.")


class ExportStarted(WireModel):
    job: JobStatus
    output: str = Field(description="Folder the pages are written to (replaced when the job ends).")


class FontInfo(WireModel):
    name: str = Field(description="PostScript name.")
    family: str
    imported: bool = Field(description="A file the user imported (removable); else a system font.")
    title: str = Field("", description="Name to show (the Chinese family name when the font has one).")
    chinese: bool = Field(False, description="Has Chinese characters (can letter a translation).")


class FontNeed(WireModel):
    """A font the lettering uses (an art style or a default face) and whether it is here."""

    font: str
    title: str
    used_by: str = Field(description="What wants it, in the user's language (e.g. 艺术字「签字笔手写」).")
    installed: bool
    hint: str = Field(description="Where to get it (the app never downloads fonts).")


class ArtStyleInfo(WireModel):
    """An SFX art style (lettering look) and the font it needs."""

    id: str
    title: str
    font: str
    installed: bool


class FontsState(WireModel):
    fonts: list[FontInfo]
    needs: list[FontNeed]
    arts: list[ArtStyleInfo] = Field(default_factory=list)


class FontImportRequest(WireModel):
    paths: list[str] = Field(min_length=1, max_length=50, description="Font files to copy into the app's font folder.")


class FontRemoveRequest(WireModel):
    name: str = Field(min_length=1, max_length=120)


class ComponentFile(WireModel):
    """One file the user downloads for a component (its name on the download page)."""

    name: str
    size: int = Field(ge=0, description="Bytes; 0 when not pinned (llama.cpp archives).")
    url: str = Field(description="Direct link to the file (pinned revision).")


class ComponentInfo(WireModel):
    """A model (or the llama.cpp runtime) the user downloads, then imports or links.

    The app never downloads it: it names the page and the files, and checks each file's sha256 when
    the user imports or links it.
    """

    id: str
    title: str = Field(description="Name shown to the user (Chinese).")
    description: str
    license: str
    size: int = Field(ge=0, description="Bytes of all its files.")
    installed: bool = Field(description="Ready to use (same as state == 'ready').")
    optional: bool = Field(description="Not needed for the core workflow.")
    supported: bool = Field(description="Runs on this computer's platform.")
    state: Literal["ready", "missing", "none"] = Field(
        "none", description="ready; missing = a linked file was moved or deleted; none = not prepared."
    )
    linked: bool = Field(False, description="Used where the user keeps it (not copied into the models folder).")
    source: str = Field("", description="Download page.")
    files: list[ComponentFile] = Field(default_factory=list)
    location: str | None = Field(None, description="Folder holding its files, when prepared.")
    needs_runtime: bool = Field(False, description="Runs in llama.cpp (the runtime component must be ready too).")


class ModelsState(WireModel):
    models: list[ComponentInfo]
    runtime: ComponentInfo | None = Field(None, description="llama.cpp, when a model on this platform needs it.")
    folder: str = Field("", description="Where imported models are copied.")


class ModelRequest(WireModel):
    id: str = Field(min_length=1, max_length=80)


class ModelAttachRequest(WireModel):
    """Import (copy) or link the files the user downloaded for one component; checked by sha256."""

    id: str = Field(min_length=1, max_length=80, description="Component id, or 'llama.cpp'.")
    paths: list[str] = Field(min_length=1, max_length=64, description="Files or folders the user picked.")
    mode: Literal["import", "link"] = "import"


class ModelScanRequest(WireModel):
    """Look through a folder for every component's files and import or link the ones found."""

    folder: str = Field(min_length=1)
    mode: Literal["import", "link"] = "link"


class GpuInfo(WireModel):
    name: str
    memory_gb: float = Field(description="Video memory (unified memory on Apple Silicon).")
    kind: Literal["apple", "nvidia", "other"]


class HardwareState(WireModel):
    """This computer and the tier recommended for it; the user decides (Settings)."""

    os: str
    arch: str
    cpu: str
    memory_gb: float
    gpu: GpuInfo | None
    tier: Literal["high", "standard", "light"] = Field(description="Recommended tier.")
    reasons: list[str] = Field(description="Why, in the user's language.")
    local_draft: bool = Field(description="Recommended: the local translation model.")
    local_redraw: bool = Field(description="Recommended: the generative redraw on this computer.")
    draft_model: str | None = Field(default=None, description="Component id of the recommended local draft model.")


# -- licence (M6) ---------------------------------------------------------------------------


LicenseStatus = Literal["none", "valid", "expired", "other_machine", "old_version", "invalid"]


class LicenseState(WireModel):
    """The licence on this computer, as the engine checked it (offline, against the embedded keys)."""

    status: LicenseStatus = Field(
        description="none: no licence; valid; expired; other_machine: a code for another computer; "
        "old_version: for an earlier major version; invalid: not signed by us or mistyped."
    )
    message: str = Field(description="One line for the user (Chinese).")
    license_id: str | None = Field(None, description="The licence number.")
    tier: str | None = Field(None, description="personal / commercial / oem.")
    features: list[str] = Field(default_factory=list, description="What it unlocks, e.g. no-watermark.")
    issued_at: datetime | None = None
    expires_at: datetime | None = Field(None, description="Last valid day; null: does not expire.")
    max_major: int | None = Field(None, description="The last major version it covers; null: any.")
    machine: str = Field(description="This computer's machine code (XXXX-XXXX-XXXX-XXXX), sent to get a code.")
    watermark_free: bool = Field(description="Exports may leave the mark off.")


class LicenseInstallRequest(WireModel):
    code: str = Field(min_length=20, max_length=400, description="The activation code we computed.")


EXPORTED_MODELS: dict[str, type[BaseModel]] = {
    "health": HealthResponse,
    "license_state": LicenseState,
    "license_install_request": LicenseInstallRequest,
    "error": ErrorResponse,
    "strip_layout": StripLayout,
    "chapter_state": ChapterState,
    "region_edit_request": RegionEditRequest,
    "job_status": JobStatus,
    "glossary_state": GlossaryState,
    "glossary_edit_request": GlossaryEditRequest,
    "sfx_dictionary_state": SfxDictionaryState,
    "sfx_edit_request": SfxEditRequest,
    "series_rules": SeriesRules,
    "clean_patch_request": CleanPatchRequest,
    "clean_regions_request": CleanRegionsRequest,
    "work_settings_state": WorkSettingsState,
    "work_settings_edit_request": WorkSettingsEditRequest,
    "typeset_defaults_edit_request": TypesetDefaultsEditRequest,
    "series_state": SeriesState,
    "rules_edit_request": RulesEditRequest,
    "models_state": ModelsState,
    "model_request": ModelRequest,
    "model_attach_request": ModelAttachRequest,
    "model_scan_request": ModelScanRequest,
    "hardware_state": HardwareState,
    "export_request": ExportRequest,
    "render_request": RenderRequest,
    "lettering_request": LetteringRequest,
    "lettering_state": LetteringState,
    "export_started": ExportStarted,
    "fonts_state": FontsState,
    "font_import_request": FontImportRequest,
    "font_remove_request": FontRemoveRequest,
}
