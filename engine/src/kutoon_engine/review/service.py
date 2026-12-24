"""Chapter-level operations used by the HTTP API."""

from __future__ import annotations

import contextlib
import gc
import logging
import os
import re
import shutil
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import numpy as np
from PIL import Image

from kutoon_engine.assets import AssetError, ModelStore
from kutoon_engine.detect import RtDetrDetector, detect_strip, group_regions, postfilter
from kutoon_engine.glossary import GlossaryStore, chapter_key, series_root
from kutoon_engine.glossary.edits import apply_glossary_ops
from kutoon_engine.glossary.extract import extract as extract_glossary
from kutoon_engine.inpaint.patch import HISTORY_DIR
from kutoon_engine.language import SOURCES, convert, convert_any
from kutoon_engine.license import LicenseStore
from kutoon_engine.llm import ChatClient, LLMRejected, LLMUnavailable, deepseek_client, polish_client
from kutoon_engine.llm.gemini import SfxAnswer
from kutoon_engine.llm.online import OnlineReader, online_client
from kutoon_engine.ocr import recognize_region, system_recognizer
from kutoon_engine.ocr.sfx import glossary_names, settle_hints, sfx_hint_reason
from kutoon_engine.ocr.vision import ENGINE_NAME as OCR_ENGINE
from kutoon_engine.ocr.vision import Recognizer, VisionUnavailable
from kutoon_engine.ocr.windows import WindowsOcrUnavailable
from kutoon_engine.review.edits import apply_ops
from kutoon_engine.review.merge import merge_detection
from kutoon_engine.review.store import RegionStore, layout_hash
from kutoon_engine.rules import RulesStore, apply_rules
from kutoon_engine.runtime.jobs import JobContext, JobFailure, JobManager
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import (
    BrushStroke,
    ChapterRegions,
    ChapterState,
    CleanInfo,
    DetectionInfo,
    DraftInfo,
    ErrorCode,
    Glossary,
    GlossaryOp,
    GlossaryState,
    Glyphs,
    JobStatus,
    MinorFlag,
    ModelState,
    OcrInfo,
    PolishInfo,
    RegionKind,
    RegionOp,
    ReplaceRule,
    ReviewState,
    SeriesRules,
    StripLayout,
    TranslateFrom,
    TypesetDefaults,
    WorkSettings,
    WorkSettingsState,
)
from kutoon_engine.script import JAPANESE
from kutoon_engine.sfx import SfxDictionaryStore
from kutoon_engine.strip import StripReader, build_layout
from kutoon_engine.translate import draft_region, installed_draft_model
from kutoon_engine.translate.draft import local_draft_enabled
from kutoon_engine.translate.polish import from_picture, is_sfx
from kutoon_engine.work import WorkStore

log = logging.getLogger(__name__)

#: "0" keeps LaMa for lettering on the artwork; anything else uses the generative eraser when installed.
CLEAN_GENERATIVE_ENV = "COMIC_CLEAN_GENERATIVE"
#: "0" keeps the system OCR even when PaddleOCR-VL is installed.
OCR_VLM_ENV = "COMIC_OCR_VLM"
#: "0" keeps the hand-made lettering masks (no segmentation model).
TEXT_SEGMENT_ENV = "COMIC_TEXT_SEGMENT"


def release_mlx() -> None:
    """Return MLX memory after a job that loaded a model (the objects are already unreachable)."""
    gc.collect()
    try:
        import mlx.core as mx

        mx.clear_cache()
    except Exception:
        pass


DETECTOR_MODEL = "ctbd-rtdetr-v2"
DETECTOR_NORMALIZATION = "imagenet"


def lettering_defaults(settings: WorkSettings) -> TypesetDefaults:
    """A work's lettering defaults with its writing resolved: unset, manga (Japanese) letters 竖排 in
    tall boxes by itself; other comics horizontally."""
    d = settings.typeset_defaults
    if d.writing is not None:
        return d
    return d.model_copy(update={"writing": "auto" if settings.source_language == "ja" else "horizontal"})


class SfxReader(Protocol):
    def read(self, image: Image.Image) -> str | None: ...
    def close(self) -> None: ...


class _Tolerant:
    """An SFX reader whose failures (a refused crop, the service down) leave that crop unread."""

    def __init__(self, reader) -> None:
        self.reader = reader
        self.name = getattr(reader, "name", "online")

    def read(self, image: Image.Image) -> str | None:
        try:
            return self.reader.read(image)
        except (LLMUnavailable, LLMRejected) as exc:
            log.warning("crop not read online: %s", exc)
            return None

    def close(self) -> None:
        self.reader.close()


def looks_like_sentence(reading: str | None, language: str = "ko") -> bool:
    """A handwriting reading that is a line of dialogue rather than a sound effect: several words,
    or five syllables and more ("그러니까 잠도 잘 오고…" next to a bubble, 1_1화 #70). Japanese
    SFX repeat a few kana (ドドドドド, ふしゅるるる): a line needs six letters, four different
    ones, none of them making up more than 40%."""
    if not reading:
        return False
    if language == "ja":
        letters = [c for c in reading if JAPANESE.match(c)]
        most = max((letters.count(c) for c in set(letters)), default=0)
        return len(letters) >= 6 and len(set(letters)) >= 4 and most <= len(letters) * 0.4
    syllables = sum(1 for ch in reading if "가" <= ch <= "힣")
    return syllables >= 5 or (" " in reading.strip() and syllables >= 3)


#: Close-up margin around a sound effect sent to Gemini (share of its long side), and the height of
#: the scene around it (strip px above and below its centre).
GEMINI_MARGIN = 0.15
GEMINI_PARALLEL = 4  # sound effects asked at once
GEMINI_SCENE = 700
#: An answer saying the SFX is drawn several times over (Qwen, not asked where: llm/qwen.py).
REPEATED = re.compile(r"重复\**\s*[:：]\s*\**\s*是|重复出现|多次出现|出现多次|多处|好几处|好几遍|反复出现")


def close_frame(reader: StripReader, region) -> tuple[int, int, int, int]:
    """The close-up of a sound effect sent to Gemini / Qwen, in strip pixels: its box plus a margin."""
    x0, y0, x1, y1 = (int(v) for v in (region.text_box or region.bubble_box))
    m = int(max(x1 - x0, y1 - y0) * GEMINI_MARGIN)
    return max(0, x0 - m), max(0, y0 - m), min(reader.layout.width, x1 + m), min(reader.layout.height, y1 + m)


def split_at_spots(region, spots, frame: tuple[int, int, int, int], update: dict | None = None) -> list:
    """One SFX region per place the same SFX is drawn (`SfxAnswer.spots`, fractions of the close-up
    `frame`), each with the region's translation: lettered at each original. Fewer than two: the
    region as it is."""
    if len(spots) < 2:
        return [region.model_copy(update=update or {})]
    fx0, fy0, fx1, fy1 = frame
    fw, fh = fx1 - fx0, fy1 - fy0
    boxes = sorted(
        ([round(fx0 + a * fw, 1), round(fy0 + b * fh, 1), round(fx0 + c * fw, 1), round(fy0 + d * fh, 1)]
         for a, b, c, d in spots),
        key=lambda box: (box[1], box[0]),
    )  # fmt: skip
    common = {
        **(update or {}),
        "bubble_box": None,
        "quad": None,
        "typeset": None,  # the whole box's adjustments mean nothing for one occurrence
        "edited": True,  # a person's (or the picture's) boxes: never replaced by a new detection
    }
    return [region.model_copy(update={**common, "id": uuid.uuid4().hex[:12], "text_box": box}) for box in boxes]


def gemini_views(reader: StripReader, region) -> tuple[Image.Image, Image.Image]:
    """(close-up, scene) of a sound effect, as the user's Gemini comparison sent them (1화)."""
    left, top, right, bottom = close_frame(reader, region)
    _, y0, _, y1 = (int(v) for v in (region.text_box or region.bubble_box))
    close = reader.crop(top, bottom).crop((left, 0, right, bottom - top))
    centre = (y0 + y1) // 2
    scene = reader.crop(max(0, centre - GEMINI_SCENE), min(reader.layout.height, centre + GEMINI_SCENE))
    return close, scene


def _gemini_sfx_update(region, answer: SfxAnswer, translator: str = "gemini") -> dict:
    """Fields a translation from the picture (Gemini or Qwen) sets on a sound effect at draft time
    (final: polish skips it). What it read becomes the source text when the OCR found none."""
    reading = answer.reading or region.sfx_reading or region.sfx_read
    source = region.source_text if (region.source_text or "").strip() else (reading or region.source_text)
    return {
        "sfx_translator": translator,
        "translation": answer.translation,
        "draft_text": answer.translation,
        "source_text": source,
        "draft_source": source,
        "sfx_reading": reading,
        "sfx_direction": answer.direction,
        "sfx_style": answer.style,
        "sfx_guessed": False,
        "polish_meaning": answer.meaning,
        "polish_note": None,
        "translation_edited": False,
        "draft_edited": False,
    }


def sfx_crop(reader: StripReader, region) -> Image.Image:
    """The SFX text box with a little context, as the handwriting model was evaluated."""
    from kutoon_engine.ocr.handwriting import CROP_MARGIN

    x0, y0, x1, y1 = (int(v) for v in (region.text_box or region.bubble_box))
    m = CROP_MARGIN
    top, bottom = max(0, y0 - m), min(reader.layout.height, y1 + m)
    return reader.crop(top, bottom).crop((max(0, x0 - m), 0, min(reader.layout.width, x1 + m), bottom - top))


#: DeepSeek polish: items per request and requests in flight.


class ChapterService:
    def __init__(
        self,
        models: ModelRegistry,
        jobs: JobManager | None = None,
        store: RegionStore | None = None,
        assets: ModelStore | None = None,
        recognizer_factory: Callable[[tuple[str, ...]], Recognizer] | None = None,
        deepseek_factory: Callable[[], ChatClient | None] | None = None,
        polish_factory: Callable[[], ChatClient | None] | None = None,
        mlx_factory: Callable[[], ChatClient] | None = None,
        glossaries: GlossaryStore | None = None,
        handwriting_factory: Callable[[], SfxReader | None] | None = None,
        sfx: SfxDictionaryStore | None = None,
        generative_factory: Callable[[], object] | None = None,
        segmenter_factory: Callable[[], object] | None = None,
        gemini_factory: Callable[[], object | None] | None = None,
        licenses: LicenseStore | None = None,
    ) -> None:
        self.models = models
        self.jobs = jobs or JobManager()
        self.store = store or RegionStore()
        self.assets = assets or ModelStore()
        self._detector: RtDetrDetector | None = None
        self._detector_lock = threading.Lock()
        self._recognizer_factory = recognizer_factory or system_recognizer
        self._recognizers: dict[tuple[str, ...], Recognizer] = {}
        self._deepseek_factory = deepseek_factory or deepseek_client
        # Polish has its own model (thinking by default); a test's fake DeepSeek serves both.
        self._polish_factory = polish_factory or deepseek_factory or polish_client
        # Sound effects are read and translated by Gemini looking at the picture when a key is set.
        self._gemini_factory = gemini_factory if gemini_factory is not None else online_client
        self._mlx_factory = mlx_factory  # tests inject a fake draft client; else the bundled model
        self.glossaries = glossaries or GlossaryStore()
        self._handwriting_factory = handwriting_factory or self._default_handwriting
        from kutoon_engine.typeset.preview import PreviewCache

        self.previews = PreviewCache()
        self.sfx = sfx or SfxDictionaryStore()
        self._generative_factory = generative_factory
        self._text_segmenter_factory = segmenter_factory
        self.rules = RulesStore()
        self.work = WorkStore()
        self.licenses = licenses or LicenseStore()
        models.register(DETECTOR_MODEL, "cpu", resident=False)
        models.register(OCR_ENGINE, "ane", resident=False)

    # -- reads / edits --------------------------------------------------------

    def _rtl(self, layout: StripLayout) -> bool:
        """Japanese manga pages are read right to left."""
        return self.settings_for(layout).source_language == "ja"

    def _ai_gate(self, layout: StripLayout) -> None:
        """The AI steps (OCR, terms, drafts, polish, SFX from the picture) know Korean only so far."""
        from kutoon_engine.language import SOURCES

        source = SOURCES.get(self.settings_for(layout).source_language)
        if source is not None and not source.ai:
            raise JobFailure(
                ErrorCode.UNSUPPORTED,
                f"{source.name}漫画目前只支持人工翻译流程：检测、审查、去字后由你填写译文",
            )

    def _seeing(self):
        """The online service that reads SFX from the picture (Gemini or Qwen), if one is set up."""
        client = self._gemini_factory() if self._gemini_factory else None
        return client if client is not None and getattr(client, "can_see", True) else None

    def _seeing_for(self, provider: str | None):
        """The reading service one SFX asks for (Gemini or Qwen; the settings' when not named or
        not set up)."""
        if provider in ("gemini", "qwen") and self._gemini_factory is online_client:
            client = online_client(provider)
            return client if client is not None and client.can_see else None
        return self._seeing()

    def _erasing(self):
        """The online image model that erases lettering (Nano Banana or Qwen), if one is set up."""
        client = self._gemini_factory() if self._gemini_factory else None
        return client if client is not None and getattr(client, "can_erase", True) else None

    @staticmethod
    def layout(path: str) -> StripLayout:
        return build_layout(path)

    def state(self, path: str) -> ChapterState:
        layout = self.layout(path)
        regions = self.store.load(layout)
        stale = regions.revision > 0 and regions.layout_hash != layout_hash(layout)
        return ChapterState(layout=layout, regions=regions, stale=stale)

    def edit(self, path: str, base_revision: int, ops: list[RegionOp]) -> ChapterRegions:
        layout = self.layout(path)
        return self.store.update(
            layout,
            lambda doc: apply_ops(doc, ops, layout.width, layout.height, rtl=self._rtl(layout)),
            base_revision=base_revision,
        )

    def set_review(self, path: str, base_revision: int, complete: bool) -> ChapterRegions:
        """Finish (or reopen) the chapter review.

        Finishing confirms every region, so later re-detection treats them all as human work.
        Reopening only clears the chapter flag; regions keep their state.
        """
        layout = self.layout(path)

        def change(doc: ChapterRegions) -> ChapterRegions:
            if not complete:
                return doc.model_copy(update={"reviewed_at": None})
            regions = [r.model_copy(update={"review": ReviewState.CONFIRMED}) for r in doc.regions]
            return doc.model_copy(update={"regions": regions, "reviewed_at": datetime.now(UTC)})

        return self.store.update(layout, change, base_revision=base_revision)

    # -- detection --------------------------------------------------------------

    def _get_detector(self) -> RtDetrDetector:
        with self._detector_lock:
            if self._detector is None:
                self.models.set_state(DETECTOR_MODEL, ModelState.LOADING)
                try:
                    path = self.assets.require(DETECTOR_MODEL, "detector.onnx")
                    self._detector = RtDetrDetector(path, normalization=DETECTOR_NORMALIZATION)
                    self.models.register(DETECTOR_MODEL, self._detector.device, resident=False)
                except AssetError as exc:
                    self.models.set_state(DETECTOR_MODEL, ModelState.FAILED)
                    raise JobFailure(ErrorCode.NOT_FOUND, str(exc)) from None
                self.models.set_state(DETECTOR_MODEL, ModelState.READY)
            return self._detector

    def start_detection(self, path: str, restore_deleted: bool = False) -> JobStatus:
        """Detect and merge. With `restore_deleted`, the boxes the user deleted are forgotten first,
        so detection may bring them back (user report 2026-11-06: deleted boxes never came back)."""
        layout = self.layout(path)  # validate the path before queueing

        def run(ctx: JobContext) -> None:
            ctx.progress("loadModel")
            detector = self._get_detector()
            reader = StripReader(layout)
            dets = detect_strip(reader, detector, progress=lambda done, total: ctx.progress("detect", done, total))
            ctx.progress("group")
            regions = group_regions(postfilter(dets, reader))
            info = DetectionInfo(model=DETECTOR_MODEL, normalization=DETECTOR_NORMALIZATION, ran_at=datetime.now(UTC))
            ctx.progress("save")

            def merge(doc: ChapterRegions) -> ChapterRegions:
                if restore_deleted:
                    doc = doc.model_copy(update={"suppressed": []})
                return merge_detection(doc, regions, info, rtl=self._rtl(layout))

            self.store.update(layout, merge)
            log.info("detection finished: %d regions in %s", len(regions), Path(layout.root).name)

        return self.jobs.submit("detect", layout.root, run)

    # -- OCR ----------------------------------------------------------------------

    @contextlib.contextmanager
    def _accurate_ocr(self, source, system: Recognizer, ctx: JobContext):
        """PaddleOCR-VL on llama.cpp for Korean when installed (Windows), else the system OCR.

        The server runs only while the regions are read, then frees its video memory. If it does
        not start, the job goes on with the system OCR rather than failing.
        """
        from kutoon_engine.ocr.vlm import MMPROJ_FILE, MODEL, MODEL_FILE, VlmRecognizer
        from kutoon_engine.runtime.llama import LlamaError, LlamaServer

        spec = self.assets.specs.get(MODEL)
        usable = (
            source.code == "ko"
            and os.environ.get(OCR_VLM_ENV, "1").strip() != "0"
            and spec is not None
            and spec.supported
            and self.assets.is_installed(MODEL)
        )
        if not usable:
            yield system
            return
        ctx.progress("ocrModel", 0, 0)
        server = LlamaServer(
            self.assets.runtime_path(spec.runtime),
            self.assets.path(MODEL, MODEL_FILE),
            mmproj=self.assets.path(MODEL, MMPROJ_FILE),
            log_file=self.assets.llama_dir / f"{MODEL}.log",
            context=4096,
        )
        try:
            server.__enter__()
        except LlamaError as exc:
            log.warning("%s did not start (%s): system OCR", MODEL, exc)
            yield system
            return
        recognizer = VlmRecognizer(server.chat, system)
        try:
            yield recognizer
        finally:
            server.__exit__(None, None, None)
            log.info("%s: %d crops read by the system OCR instead", MODEL, recognizer.fallbacks)

    def _manga_ocr_installed(self) -> bool:
        from kutoon_engine.ocr.manga import MODEL

        spec = self.assets.specs.get(MODEL)
        return spec is not None and spec.supported and self.assets.is_installed(MODEL)

    @contextlib.contextmanager
    def _source_ocr(self, source, online, ctx: JobContext):
        """The recognizer for the work's language: Korean as before (PaddleOCR-VL or the system
        OCR); Japanese with manga-ocr, else Gemini / Qwen."""
        if source.code != "ja":
            with self._accurate_ocr(source, self._get_recognizer(source.vision), ctx) as recognizer:
                yield recognizer
            return
        if self._manga_ocr_installed():
            ctx.progress("ocrModel", 0, 0)
            yield self._manga_ocr()
        else:
            yield OnlineReader(online, source.code)

    def _manga_ocr(self):
        """manga-ocr, loaded once (its files may be linked from different folders: gathered)."""
        from kutoon_engine.ocr.manga import MODEL, MangaOcrRecognizer

        with self._detector_lock:
            key = (MODEL,)
            if key not in self._recognizers:
                self._recognizers[key] = MangaOcrRecognizer(self._model_folder(MODEL))
            return self._recognizers[key]

    def _model_folder(self, model: str) -> Path:
        """One folder holding all of a model's files (a link folder when they live apart)."""
        files = [self.assets.path(model, f.name) for f in self.assets.spec(model).files]
        parents = {p.parent for p in files}
        if len(parents) == 1:
            return parents.pop()
        folder = self.assets.root / ".gathered" / model
        folder.mkdir(parents=True, exist_ok=True)
        for source in files:
            target = folder / source.name
            if target.is_symlink() or target.exists():
                target.unlink()
            try:
                target.symlink_to(source)
            except OSError:  # Windows without the right to make links
                shutil.copyfile(source, target)
        return folder

    def _get_recognizer(self, languages: tuple[str, ...]) -> Recognizer:
        with self._detector_lock:
            if languages not in self._recognizers:
                try:
                    self._recognizers[languages] = self._recognizer_factory(languages)
                except (VisionUnavailable, WindowsOcrUnavailable) as exc:
                    self.models.set_state(OCR_ENGINE, ModelState.FAILED)
                    raise JobFailure(ErrorCode.UNSUPPORTED, str(exc)) from None
                self.models.set_state(OCR_ENGINE, ModelState.READY)
            return self._recognizers[languages]

    # -- work settings (languages) --------------------------------------------------------

    def settings_for(self, layout: StripLayout) -> WorkSettings:
        return self.work.load(series_root(layout.root))[0]

    def defaults_for(self, layout: StripLayout) -> TypesetDefaults:
        """The work's lettering defaults, its writing resolved (unset: 竖排 by itself for Japanese)."""
        return lettering_defaults(self.settings_for(layout))

    def work_state(self, path: str) -> WorkSettingsState:
        return self.work.state(series_root(self.layout(path).root))

    def save_work(
        self, path: str, base_revision: int, source: str, target: str, workflow: str | None = None
    ) -> WorkSettingsState:
        return self.work.save(series_root(self.layout(path).root), base_revision, source, target, workflow)

    def save_typeset_defaults(self, path: str, base_revision: int, defaults: TypesetDefaults) -> WorkSettingsState:
        return self.work.save_typeset(series_root(self.layout(path).root), base_revision, defaults)

    def convert_chapter(self, path: str, target: str) -> ChapterRegions:
        """Converts this chapter's translations to the target script (after the work's target changed).

        Keeps every flag as it is (a hand-edited translation stays hand-edited, a polished one can
        still be re-polished)."""
        layout = self.layout(path)

        def change(current: ChapterRegions) -> ChapterRegions:
            regions = [
                r.model_copy(update={"translation": convert_any(r.translation, target)}) if r.translation else r
                for r in current.regions
            ]
            return current.model_copy(update={"regions": regions})

        return self.store.update(layout, change)

    def _default_handwriting(self) -> SfxReader | None:
        """The SFX reader, or None when its model is not installed (OCR then works as before)."""
        from kutoon_engine.ocr.handwriting import MMPROJ_FILE, MODEL_FILE, MODEL_NAME, HandwritingReader

        spec = self.assets.specs.get(MODEL_NAME)
        if spec is None or not spec.supported or not self.assets.is_installed(MODEL_NAME):
            # Optional (Settings → 可选组件): Gemini reads the SFX; without it polish guesses them.
            log.info("%s not installed: hand-drawn SFX are left to Gemini / the polish step", MODEL_NAME)
            return None
        return HandwritingReader(
            self.assets.runtime_path(spec.runtime),
            self.assets.path(MODEL_NAME, MODEL_FILE),
            self.assets.path(MODEL_NAME, MMPROJ_FILE),
            log_file=self.assets.llama_dir / f"{MODEL_NAME}.log",
        )

    def start_ocr(self, path: str, region_ids: list[str] | None = None) -> JobStatus:
        """Recognize source text of a reviewed chapter, or read `region_ids` again (their source is
        replaced even if a person typed it).

        Print is read by the text OCR, drawn glyphs by the handwriting model (or online): as a
        person set a region's glyphs, else SFX are drawn and the rest is printed unless the text
        OCR reads nothing useful. Regions whose text a person corrected are skipped. Free-text
        regions get `sfxHint` when the result looks like a sound effect.
        """
        only = set(region_ids) if region_ids else None
        layout = self.layout(path)
        self._ai_gate(layout)
        if self.store.load(layout).reviewed_at is None:
            raise JobFailure(ErrorCode.REVIEW_REQUIRED, "请先完成这一话的审查，再识别文字")

        settings = self.settings_for(layout)
        source = SOURCES[settings.source_language]
        # Japanese: manga-ocr reads the bubbles; Gemini / Qwen read what it cannot (hand-drawn SFX
        # and handwriting), and everything when it is not installed. Apple Vision cannot read
        # vertical Japanese (11 of 16 bubbles empty on 笑面夜叉 第4话).
        online = online_client() if source.code == "ja" else None
        if online is not None and not online.can_see:
            online = None
        if source.code == "ja" and online is None and not self._manga_ocr_installed():
            raise JobFailure(
                ErrorCode.NOT_CONFIGURED,
                "识别日文需要先在「设置 → 模型」导入 manga-ocr，或在设置里填写 Gemini / 阿里云百炼的 API Key",
            )

        def run(ctx: JobContext) -> None:
            reader = StripReader(layout)
            snapshot = self.store.load(layout)
            wanted = [r for r in snapshot.regions if (r.id in only if only is not None else not r.text_edited)]

            def printed(r) -> bool:  # read by the text OCR
                return r.glyphs is Glyphs.PRINT if r.glyphs_edited else r.kind is not RegionKind.SFX

            todo = [r for r in wanted if printed(r)]
            results: dict[str, tuple[str | None, float | None, str | None]] = {}  # text, confidence, hint
            with self._source_ocr(source, online, ctx) as recognizer:
                for i, region in enumerate(todo, 1):
                    ctx.progress("ocr", i - 1, len(todo))
                    try:
                        text, confidence = recognize_region(recognizer, reader, region)
                    except (LLMUnavailable, LLMRejected) as exc:
                        log.warning("region %s not read online: %s", region.id, exc)
                        text, confidence = None, None
                    results[region.id] = (text, confidence, sfx_hint_reason(region.kind, text, source.code))

            # Hand-drawn SFX: Vision misses them, the handwriting model reads them (as a hint).
            sfx = [
                r
                for r in (wanted if only is not None else snapshot.regions)
                if (
                    (r.glyphs is Glyphs.DRAWN)
                    if r.glyphs_edited
                    else (
                        r.kind is RegionKind.SFX
                        or (r.id in results and results[r.id][2])
                        or (r.sfx_hint and r.text_edited)
                        # Manga: text outside bubbles is hand-lettered (SFX, asides), which manga-ocr
                        # turns into a fluent wrong sentence (ごろん → こうしてるんでしょう…): read online too.
                        or (source.code == "ja" and r.kind is RegionKind.TEXT and r.id in results)
                    )
                )
            ]
            # Handwritten lines Vision reads nothing from (dialogue written beside a bubble, 1_1화
            # #70): the handwriting model reads them as their source text.
            sfx_ids = {r.id for r in sfx}
            blank = [r for r in todo if r.id not in sfx_ids and not (results[r.id][0] or "").strip()]
            readings: dict[str, str | None] = {}
            handwritten: dict[str, str] = {}
            sounds: set[str] = set()  # free text read as a sound effect: suggested as one
            # The handwriting model reads Hangul only; a Japanese work's are read online.
            handwriting = None
            if sfx or blank:
                if source.code == "ko":
                    handwriting = self._handwriting_factory()
                elif online is not None:
                    handwriting = _Tolerant(OnlineReader(online, source.code))
            if handwriting is not None:
                # Online reads wait on the network: several crops at once (the local model reads
                # one at a time anyway).
                ahead: dict[str, str | None] = {}
                if isinstance(handwriting, _Tolerant):
                    with ThreadPoolExecutor(GEMINI_PARALLEL) as pool:
                        futures = {pool.submit(handwriting.read, sfx_crop(reader, r)): r.id for r in [*sfx, *blank]}
                        for done, future in enumerate(as_completed(futures), 1):
                            ahead[futures[future]] = future.result()
                            ctx.progress("sfxRead", done, len(futures))

                def read(region) -> str | None:
                    if region.id in ahead:
                        return ahead[region.id]
                    return handwriting.read(sfx_crop(reader, region))

                try:
                    for i, region in enumerate(sfx, 1):
                        ctx.progress("sfxRead", i - 1, len(sfx) + len(blank))
                        reading = read(region)
                        if (
                            region.kind is RegionKind.TEXT
                            and region.id in results
                            and looks_like_sentence(reading, source.code)
                        ):
                            handwritten[region.id] = reading.strip()  # handwritten dialogue, not an SFX
                        elif source.code == "ja":
                            # A vertical SFX comes back one kana per line: one word.
                            word = "".join((reading or "").split()) or None
                            readings[region.id] = word
                            if word and region.kind is RegionKind.TEXT and region.id in results:
                                handwritten[region.id] = word
                                sounds.add(region.id)
                        else:
                            readings[region.id] = reading
                    for i, region in enumerate(blank, len(sfx) + 1):
                        ctx.progress("sfxRead", i - 1, len(sfx) + len(blank))
                        text = read(region)
                        if text and len(text.strip()) >= 2:
                            handwritten[region.id] = text.strip()
                finally:
                    handwriting.close()
            ctx.progress("save", len(todo), len(todo))

            def change(doc: ChapterRegions) -> ChapterRegions:
                # Apply by id onto the *current* document: the reviewer may have edited meanwhile.
                regions = []
                for r in doc.regions:
                    ours = only is not None and r.id in only
                    if ours:
                        r = r.model_copy(update={"text_edited": False})
                    if r.id in results and not r.text_edited:
                        text, confidence, reason = results[r.id]
                        if r.id in handwritten:
                            text, confidence = handwritten[r.id], None
                            reason = "short" if r.id in sounds else sfx_hint_reason(r.kind, text, source.code)
                        r = r.model_copy(
                            update={
                                "source_text": text,
                                "ocr_confidence": confidence,
                                "sfx_hint": reason is not None,
                                "sfx_hint_reason": reason,
                            }
                        )
                    if r.id in readings:
                        raw = readings[r.id]
                        snapped = self.sfx.snap(source.code, raw)
                        update = {"sfx_read": snapped, "sfx_read_raw": raw if snapped != raw else None}
                        drawn_by_hand = r.glyphs_edited and r.glyphs is Glyphs.DRAWN
                        if snapped and not r.text_edited and (drawn_by_hand or not (r.source_text or "").strip()):
                            # What was read is the source: the text OCR found nothing, or a person
                            # said the glyphs are drawn (the text OCR's reading is not wanted).
                            update["source_text"] = snapped
                        r = r.model_copy(update=update)
                    if not r.glyphs_edited and (r.id in results or r.id in readings):
                        # Drawn: read by the handwriting model (an SFX, or what the text OCR missed).
                        drawn = r.id in handwritten or (r.id in readings and r.id not in results)
                        drawn = drawn or (r.id in readings and not (results[r.id][0] or "").strip())
                        r = r.model_copy(update={"glyphs": Glyphs.DRAWN if drawn else Glyphs.PRINT})
                    regions.append(r)
                regions = self._settle_hints(layout, regions, source.code)
                info = OcrInfo(
                    engine=recognizer.name,
                    language=source.code,
                    ran_at=datetime.now(UTC),
                    sfx_reader=getattr(handwriting, "name", "handwriting") if handwriting is not None else None,
                )
                return doc.model_copy(update={"regions": regions, "ocr": info})

            self.store.update(layout, change)
            log.info("ocr finished: %d regions in %s", len(results), Path(layout.root).name)

        return self.jobs.submit("ocr", layout.root, run)

    # -- glossary (series level) -----------------------------------------------------

    def glossary_state(self, path: str) -> GlossaryState:
        layout = self.layout(path)  # validates the chapter path
        root = series_root(layout.root)
        return GlossaryState(
            series_root=str(root), chapter_key=chapter_key(layout.root), glossary=self.glossaries.load(root)
        )

    def edit_glossary(self, path: str, base_revision: int, ops: list[GlossaryOp]) -> Glossary:
        root = series_root(self.layout(path).root)
        return self.glossaries.update(root, lambda g: apply_glossary_ops(g, ops), base_revision=base_revision)

    # -- replacement rules (per work) ----------------------------------------------------

    def rules_state(self, path: str) -> SeriesRules:
        return self.rules.load(series_root(self.layout(path).root))

    def save_rules(self, path: str, base_revision: int, rules: list[ReplaceRule]) -> SeriesRules:
        return self.rules.save(series_root(self.layout(path).root), base_revision, rules)

    def _settle_hints(self, layout: StripLayout, regions: list, language: str) -> list:
        """SFX suggestions checked against the work's names and terms and the SFX dictionary."""
        names = glossary_names(self.glossaries.load(series_root(layout.root)))
        lookup = self.sfx.lookup(language)
        return settle_hints(regions, names, lambda text: bool(lookup(text)))

    def start_glossary(self, path: str) -> JobStatus:
        """Extract characters, terms and forms of address of this chapter with DeepSeek."""
        layout = self.layout(path)
        self._ai_gate(layout)
        doc = self.store.load(layout)
        if doc.reviewed_at is None:
            raise JobFailure(ErrorCode.REVIEW_REQUIRED, "请先完成这一话的审查")
        if doc.ocr is None:
            raise JobFailure(ErrorCode.REVIEW_REQUIRED, "请先识别文字")
        client = self._deepseek_factory()
        if client is None:
            raise JobFailure(ErrorCode.NOT_CONFIGURED, "未设置 DeepSeek API Key（在 App 设置里填写）")
        root, key = series_root(layout.root), chapter_key(layout.root)
        language = self.settings_for(layout).source_language

        def run(ctx: JobContext) -> None:
            ctx.progress("glossary")
            regions = self.store.load(layout).regions
            current = self.glossaries.load(root)
            try:
                merged, usage = extract_glossary(client, current, regions, key, language)
            except LLMRejected as exc:
                raise JobFailure(ErrorCode.UPSTREAM, str(exc)) from None
            except LLMUnavailable as exc:
                raise JobFailure(ErrorCode.UPSTREAM, f"{exc}（稍后重试）") from None
            ctx.progress("save")

            def change(latest: Glossary) -> Glossary:
                # Re-merge onto the latest file if a person edited it while DeepSeek was thinking:
                # keep their edits, add only what is new.
                if latest.revision == current.revision:
                    return merged
                fresh = merged.model_copy(deep=True)
                fresh.characters = latest.characters + [
                    c for c in merged.characters if c.id not in {x.id for x in current.characters}
                ]
                fresh.terms = latest.terms + [t for t in merged.terms if t.id not in {x.id for x in current.terms}]
                fresh.addresses = latest.addresses + [
                    a for a in merged.addresses if a.id not in {x.id for x in current.addresses}
                ]
                return fresh

            self.glossaries.update(root, change)
            # New names: a suggested SFX that is one of them is not a sound effect.
            self.store.update(
                layout, lambda d: d.model_copy(update={"regions": self._settle_hints(layout, d.regions, language)})
            )
            log.info("glossary extracted for %s (%s tokens)", key, usage.get("total_tokens"))

        return self.jobs.submit("glossary", layout.root, run)

    # -- draft translation (local Hy-MT3) ------------------------------------------------

    def _translation_gate(self, layout: StripLayout) -> tuple[Path, str]:
        """Safety and order checks shared by draft and polish. Fails closed on the minors check."""
        doc = self.store.load(layout)
        if doc.reviewed_at is None:
            raise JobFailure(ErrorCode.REVIEW_REQUIRED, "请先完成这一话的审查")
        if doc.ocr is None:
            raise JobFailure(ErrorCode.REVIEW_REQUIRED, "请先识别文字")
        root, key = series_root(layout.root), chapter_key(layout.root)
        check = self.glossaries.load(root).chapters.get(key)
        if check is None:
            raise JobFailure(ErrorCode.REVIEW_REQUIRED, "请先提取这一话的人物与术语（也是翻译前的内容安全检查）")
        if check.minor is MinorFlag.HIT:
            raise JobFailure(ErrorCode.BLOCKED, "这一话命中未成年人内容检查，不进行翻译")
        return root, key

    @staticmethod
    def needs_draft(region) -> bool:
        """Regions with real source text, SFX too unless translated from the picture (by default an
        SFX is translated from its text: drafted like a line, polish settles it). An unconfirmed SFX
        guess is drafted as its kind until a person makes it an SFX."""
        return bool((region.source_text or "").strip()) and not from_picture(region) and not region.draft_edited

    @contextlib.contextmanager
    def _draft_client(self, model: str | None, *, enabled: bool, ctx: JobContext):
        """A chat client for the drafts: the bundled llama.cpp serving `model` for this job only."""
        if not enabled:
            yield None
            return
        if self._mlx_factory is not None:
            yield self._mlx_factory()
            return
        from kutoon_engine.runtime.llama import LlamaError, LlamaServer

        spec = self.assets.spec(model)
        file = spec.files[0].name
        ctx.progress("loadModel", 0, 0)
        server = LlamaServer(
            self.assets.runtime_path(spec.runtime),
            self.assets.path(model, file),
            log_file=self.assets.llama_dir / f"{model}.log",
        )
        try:
            server.__enter__()
        except LlamaError as exc:
            raise JobFailure(ErrorCode.UPSTREAM, f"本地初译模型启动失败：{exc}") from exc
        try:
            yield ChatClient(base=server.url + "/v1", model=Path(file).stem, key=None, first_token=120.0)
        finally:
            server.__exit__(None, None, None)

    def start_draft(self, path: str, concurrency: int = 2, region_ids: list[str] | None = None) -> JobStatus:
        """Draft every region with source text, or just `region_ids` (redone even if edited by hand)."""
        only = set(region_ids) if region_ids else None
        layout = self.layout(path)
        self._ai_gate(layout)
        root, _key = self._translation_gate(layout)
        language = self.settings_for(layout).source_language
        # Without the local model the dialogue is left to polish (DeepSeek translates it directly);
        # the draft step then only has Gemini read the sound effects.
        local = local_draft_enabled()
        draft_model = installed_draft_model(self.assets) if local and self._mlx_factory is None else None
        if local and self._mlx_factory is None and draft_model is None:
            raise JobFailure(
                ErrorCode.NOT_CONFIGURED,
                "本地初译模型还没准备好：在「设置 → 本机与模型」导入或关联 Hy-MT3-7B，"
                "或把初译方式改成「DeepSeek 直接翻译」",
            )
        client_ref: list[ChatClient | None] = [None]

        def run(ctx: JobContext) -> None:
            from concurrent.futures import ThreadPoolExecutor

            doc = self.store.load(layout)
            glossary = self.glossaries.load(root)
            regions = doc.regions
            if not local:
                todo = []
            elif only is None:
                todo = [i for i, r in enumerate(regions) if self.needs_draft(r)]
            else:
                todo = [i for i, r in enumerate(regions) if r.id in only and (r.source_text or "").strip()]
            # Sound effects: Gemini reads each one from the picture and translates it, alongside the
            # local model's drafts of the dialogue (user's split, 2026-11-07). Polish keeps them.
            gemini = self._seeing()
            sfx_todo = []
            if gemini is not None:
                sfx_todo = [
                    r
                    for r in regions
                    if from_picture(r)
                    and (r.id in only if only is not None else not (r.translation_edited or r.sfx_translator))
                ]
                todo = [i for i in todo if not from_picture(regions[i])]  # read from the picture: not the local model
            total = len(todo) + len(sfx_todo)
            results: dict[str, tuple[str | None, str | None]] = {}
            sfx_results: dict[str, SfxAnswer] = {}
            # One SFX may ask for Gemini or Qwen by name; the others use the settings' service.
            readers: dict[str | None, object | None] = {None: gemini}

            def reader_for(region):
                wanted = (
                    region.translate_from.value
                    if region.translate_from in (TranslateFrom.GEMINI, TranslateFrom.QWEN)
                    else None
                )
                if wanted not in readers:
                    readers[wanted] = self._seeing_for(wanted) or gemini
                return readers[wanted]

            if gemini is not None:
                for r in sfx_todo:
                    reader_for(r)  # built before the threads start
            names: dict[str, str] = {}
            frames: dict[str, tuple[int, int, int, int]] = {}
            done = [0]
            done_lock = threading.Lock()
            ctx.progress("draft", 0, total)

            def tick() -> None:
                with done_lock:
                    done[0] += 1
                    ctx.progress("draft", done[0], total)

            def work(index: int):
                region = regions[index]
                previous = [r for r in regions[max(0, index - 3) : index] if r.source_text and not r.sfx_hint]
                return region, draft_region(client_ref[0], region, previous, glossary, language=language)

            def ask_gemini(region):
                close, scene = gemini_views(reader, region)
                frames[region.id] = close_frame(reader, region)
                service = reader_for(region)
                names[region.id] = getattr(service, "vision_name", None) or "gemini"
                try:
                    answer = service.sfx(close, scene, language)
                    log.info("%s SFX %s: %s", names[region.id], region.id, answer.full.replace("\n", " ")[:300])
                    if not answer.spots and names[region.id] != "gemini" and REPEATED.search(answer.full):
                        # Qwen is not asked where (it places them badly) but says when it repeats
                        # ("짝짝重复出现多次"): then Gemini, if set up, finds each place.
                        answer = replace(answer, spots=self._locate(close, scene, language, region.id))
                    # "Not lettering" is not trusted: it also said so of a faint 두근 and of the
                    # small SFX the user had to report as missed (1화 #58, #115). Left as before.
                    return region, answer if answer.translation else None
                except (LLMUnavailable, LLMRejected) as exc:
                    log.warning("Gemini SFX %s failed (polish will guess it): %s", region.id, exc)
                    return region, None
                finally:
                    tick()

            reader = StripReader(layout)
            with (
                self._draft_client(draft_model, enabled=local and bool(todo), ctx=ctx) as client,
                ThreadPoolExecutor(max_workers=GEMINI_PARALLEL) as sfx_pool,
                ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool,
            ):
                client_ref[0] = client
                sfx_futures = [sfx_pool.submit(ask_gemini, r) for r in sfx_todo]
                for region, result in pool.map(work, todo):
                    results[region.id] = (result.text, region.source_text)
                    if result.error:
                        log.warning("draft failed for a region: %s", result.error)
                    tick()
                for future in sfx_futures:
                    region, answer = future.result()
                    if answer is not None:
                        sfx_results[region.id] = answer
            if todo and all(text is None for text, _ in results.values()) and not sfx_results:
                raise JobFailure(
                    ErrorCode.UPSTREAM, "本地初译模型没有返回结果，请重试；仍然失败时把初译方式改成「跳过初译」"
                )

            def change(current):
                updated = []
                for r in current.regions:
                    if r.id in results and (only is not None or not r.draft_edited):
                        text, source = results[r.id]
                        if text is not None and r.source_text == source:
                            r = r.model_copy(update={"draft_text": text, "draft_source": source, "draft_edited": False})
                    answer = sfx_results.get(r.id)
                    if answer is not None and (only is not None or not r.translation_edited):
                        update = _gemini_sfx_update(r, answer, names.get(r.id) or "gemini")
                        # Drawn several times over (a crowd's 짝짝): lettered at each place.
                        updated.extend(split_at_spots(r, answer.spots, frames[r.id], update))
                        continue
                    updated.append(r)
                ok = sum(1 for text, _ in results.values() if text) + len(sfx_results)
                parts = [client_ref[0].model] if client_ref[0] is not None else ["无本地初译"]
                model = " + ".join(parts + ([getattr(gemini, "model", "")] if sfx_todo else []))
                info = DraftInfo(model=model, ran_at=datetime.now(UTC), drafted=ok, failed=total - ok)
                if only is not None and current.draft is not None:
                    info = current.draft  # one sentence redone: the chapter's draft record stands
                return current.model_copy(update={"regions": updated, "draft": info})

            ctx.progress("save", total, total)
            self.store.update(layout, change)

        return self.jobs.submit("draft", layout.root, run)

    # -- polish (DeepSeek) ------------------------------------------------------------------

    def start_polish(self, path: str, region_ids: list[str] | None = None) -> JobStatus:
        """Polish dialogue and infer SFX for the whole chapter (or just `region_ids`) with DeepSeek.

        Selected regions are redone even if a person edited them (the reviewer asked for it) and
        still see the whole chapter as context.
        """
        only = set(region_ids) if region_ids else None
        from kutoon_engine.translate.polish import (
            UNREADABLE_SFX_NOTE,
            Polished,
            batch_plan,
            batches,
            chapter_text,
            is_sfx,
            needs_polish,
            polish_batch,
        )

        layout = self.layout(path)
        self._ai_gate(layout)
        root, _key = self._translation_gate(layout)
        client = self._polish_factory()
        if client is None:
            raise JobFailure(ErrorCode.NOT_CONFIGURED, "未设置 DeepSeek API Key（在 App 设置里填写）")

        def run(ctx: JobContext) -> None:
            doc = self.store.load(layout)
            glossary = self.glossaries.load(root)
            reader = StripReader(layout)
            numbers = {r.id: i for i, r in enumerate(doc.regions, 1)}
            if only is None:
                todo = [r for r in doc.regions if needs_polish(r)]
            else:
                todo = [
                    r
                    for r in doc.regions
                    if r.id in only and needs_polish(r.model_copy(update={"translation_edited": False}))
                ]
            # The handwriting model saw no letters and Vision read nothing: probably a misdetection
            # (a lamp, a flower). Not guessed, so 去字 does not erase artwork; the reviewer decides.
            unreadable = {}
            if only is None and doc.ocr is not None and doc.ocr.sfx_reader:
                for r in todo:
                    if is_sfx(r) and not r.sfx_read and not (r.source_text or "").strip():
                        unreadable[r.id] = Polished(translation=None, note=UNREADABLE_SFX_NOTE)
                todo = [r for r in todo if r.id not in unreadable]
            chapter = chapter_text(doc.regions, numbers)
            settings = self.settings_for(layout)
            sfx_lookup = self.sfx.lookup(settings.source_language)
            rules = self.rules.load(root).rules
            target = settings.target_language
            size, parallel = batch_plan(client.model)
            groups = batches(todo, size)
            results = dict(unreadable)
            failures: list[str] = []
            # Progress counts answered items as they stream in. Until the first one arrives the
            # model is still thinking: reported as "think" with no total (the app shows a busy bar).
            answered = [0] * len(groups)
            progress_lock = threading.Lock()
            ctx.progress("think")

            def report(index: int, count: int) -> None:
                with progress_lock:
                    if count <= answered[index]:
                        return
                    answered[index] = count
                    ctx.progress("polish", sum(answered), len(todo))

            # Batches run in parallel: every batch already sees the whole chapter's source, so
            # waiting for the previous batch's translations only cost time (2026-11-04: ~4× faster).
            def work(index, group):
                return polish_batch(
                    client,
                    group,
                    numbers,
                    glossary,
                    [],
                    reader,
                    chapter,
                    sfx_lookup,
                    on_items=lambda n: report(index, n),
                    language=settings.source_language,
                )

            with ThreadPoolExecutor(parallel) as pool:
                futures = [pool.submit(work, i, group) for i, group in enumerate(groups)]
                for future in as_completed(futures):
                    try:
                        results.update(future.result())
                    except LLMRejected as exc:
                        raise JobFailure(ErrorCode.UPSTREAM, str(exc)) from None
                    except LLMUnavailable as exc:
                        log.warning("polish batch failed: %s", exc)
                        failures.append(str(exc))
            if failures and not results:
                raise JobFailure(ErrorCode.UPSTREAM, f"{failures[0]}（稍后重试）")
            ctx.progress("save", len(todo), len(todo))

            def change(current):
                updated = []
                for r in current.regions:
                    res = results.get(r.id)
                    if res is not None and (only is not None or not r.translation_edited):
                        r = r.model_copy(
                            update={
                                # Internally simplified; traditional targets converted, then the
                                # work's rules (written in the target script) applied.
                                "translation": apply_rules(convert(res.translation, target), rules),
                                "sfx_reading": res.sfx_reading,
                                "sfx_guessed": res.sfx_guessed,
                                "polish_note": res.note,
                                "polish_meaning": res.meaning,
                                "polish_change": res.change,
                                "translation_edited": False,
                            }
                        )
                    updated.append(r)
                ok = sum(1 for v in results.values() if v.translation)
                info = PolishInfo(model=client.model, ran_at=datetime.now(UTC), polished=ok, failed=len(todo) - ok)
                if only is not None and current.polish is not None:
                    info = current.polish  # one sentence redone: the chapter's polish record stands
                return current.model_copy(update={"regions": updated, "polish": info})

            self.store.update(layout, change)

        return self.jobs.submit("polish", layout.root, run)

    # -- erase source text (去字) --------------------------------------------------------------

    def slice_image(self, path: str, index: int, kind: str) -> Path:
        """The file of one slice as the editor shows it: the original, or its clean image."""
        layout = self.layout(path)
        if not 0 <= index < len(layout.slices):
            raise JobFailure(ErrorCode.NOT_FOUND, "没有这一张图")
        s = layout.slices[index]
        if kind == "original":
            return Path(layout.root) / s.file
        doc = self.store.load(layout)
        if doc.clean is None:
            raise JobFailure(ErrorCode.NOT_FOUND, "还没有去字")
        return Path(layout.root) / doc.clean.folder / f"{Path(s.file).stem}.png"

    @staticmethod
    def _clean_folder_name(doc: ChapterRegions) -> str:
        """Where the clean images are (or will be): before any 去字 the preview letters the originals."""
        from kutoon_engine.inpaint.clean import CLEAN_DIR
        from kutoon_engine.review.store import DATA_DIR

        return doc.clean.folder if doc.clean is not None and doc.clean.folder else f"{DATA_DIR}/{CLEAN_DIR}"

    def render_preview(self, path: str, index: int, rows=None, regions=None, fonts=None) -> bytes:
        """One slice (or a band of its native rows) with its translations lettered, as JPEG."""
        from kutoon_engine.typeset.lettering import Fonts

        layout = self.layout(path)
        if not 0 <= index < len(layout.slices):
            raise JobFailure(ErrorCode.NOT_FOUND, "没有这一张图")
        doc = self.store.load(layout)
        faces = Fonts(fonts.dialogue, fonts.sfx, fonts.sfx_soft) if fonts is not None else Fonts()
        image = self.previews.get(layout, self._clean_folder_name(doc)).render(
            index,
            regions if regions is not None else doc.regions,
            self.defaults_for(layout),
            faces,
            rows=(rows[0], rows[1]) if rows else None,
        )
        if image is None:
            raise JobFailure(ErrorCode.NOT_FOUND, "缺少这一张的去字图")
        return image

    def lettering(self, path: str, index: int, regions=None, fonts=None):
        """Where each text of one slice is lettered (centre, block size, font size, lines, turn)."""
        from kutoon_engine.schemas import LetteringState
        from kutoon_engine.typeset.lettering import Fonts

        layout = self.layout(path)
        if not 0 <= index < len(layout.slices):
            raise JobFailure(ErrorCode.NOT_FOUND, "没有这一张图")
        doc = self.store.load(layout)
        faces = Fonts(fonts.dialogue, fonts.sfx, fonts.sfx_soft) if fonts is not None else Fonts()
        items = self.previews.get(layout, self._clean_folder_name(doc)).lettering(
            index, regions if regions is not None else doc.regions, self.defaults_for(layout), faces
        )
        if items is None:
            raise JobFailure(ErrorCode.NOT_FOUND, "缺少这一张的去字图")
        return LetteringState(items=items)

    def start_export(
        self, path: str, image_format: str = "jpg", quality: int = 92, fonts=None, watermark: bool = True
    ) -> tuple[JobStatus, str]:
        """Render every page with its translations into `<series>/译图/<chapter>/` (engine lettering)."""
        from kutoon_engine.typeset.export import ExportError, export_chapter, output_folder
        from kutoon_engine.typeset.lettering import Fonts

        layout = self.layout(path)
        doc = self.store.load(layout)
        if doc.clean is None:
            raise JobFailure(ErrorCode.REVIEW_REQUIRED, "请先去字，再导出")
        # The mark comes off only with a licence that allows it (M6); asked for anyway, it stays.
        watermark = watermark or not self.licenses.watermark_free()
        settings = self.settings_for(layout)
        target = settings.target_language
        faces = Fonts(fonts.dialogue, fonts.sfx, fonts.sfx_soft) if fonts is not None else Fonts()
        output = output_folder(Path(layout.root), target)

        def run(ctx: JobContext) -> None:
            current = self.store.load(layout)
            try:
                export_chapter(
                    layout,
                    current.regions,
                    current.clean.folder if current.clean else doc.clean.folder,
                    target,
                    defaults=lettering_defaults(settings),
                    fonts=faces,
                    image_format=image_format,
                    quality=quality,
                    progress=lambda done, total: ctx.progress("export", done, total),
                    **({} if watermark else {"watermark": None}),
                )
            except ExportError as exc:
                raise JobFailure(ErrorCode.NOT_FOUND, str(exc)) from exc

        return self.jobs.submit("export", layout.root, run), str(output)

    def start_clean(self, path: str) -> JobStatus:
        """Write one clean image per slice into `<chapter>/.comic_translate/clean/`."""
        from kutoon_engine.inpaint.clean import CLEAN_DIR, clean_chapter
        from kutoon_engine.inpaint.lama import LamaInpainter
        from kutoon_engine.review.store import DATA_DIR

        layout = self.layout(path)
        if self.store.load(layout).reviewed_at is None:
            raise JobFailure(ErrorCode.REVIEW_REQUIRED, "请先完成这一话的审查")

        def lama() -> LamaInpainter:
            try:
                return LamaInpainter(self.assets.require("lama-fp32", "lama.onnx"))
            except AssetError as exc:
                raise JobFailure(ErrorCode.NOT_FOUND, str(exc)) from None

        def run(ctx: JobContext) -> None:
            doc = self.store.load(layout)
            ctx.progress("clean", 0, 1)
            try:
                canvas, report = clean_chapter(
                    layout,
                    doc.regions,
                    lama,
                    lambda d, t: ctx.progress("clean", d, t),
                    self._eraser_factory(),
                    self._segmenter_factory(),
                    self._erasing,
                    # A person translates afterwards: every reviewed box is erased, translated or not.
                    force=self.settings_for(layout).workflow == "manual",
                    stop=ctx.check,
                )
            finally:
                release_mlx()  # the generative model's weights and cache (~3.5 GB)
            log.info(
                "clean: %d filled, %d inpainted (%d generative), %d escalated, %d flagged %s",
                report.solid,
                report.inpainted,
                report.generated,
                report.escalated,
                len(report.flagged),
                report.flagged,
            )
            ctx.progress("save")
            folder = Path(layout.root) / DATA_DIR / CLEAN_DIR
            canvas.save(folder)
            shutil.rmtree(folder / HISTORY_DIR, ignore_errors=True)  # touch-ups of the old images
            info = CleanInfo(
                ran_at=datetime.now(UTC),
                solid=report.solid,
                inpainted=report.inpainted,
                folder=f"{DATA_DIR}/{CLEAN_DIR}",
            )
            self.store.update(layout, lambda current: current.model_copy(update={"clean": info}))

        return self.jobs.submit("clean", layout.root, run)

    def _segmenter_factory(self):
        """Loader for the text segmentation model, or None when not installed (hand-made masks)."""
        from kutoon_engine.inpaint.segment import MODEL, TextSegmenter

        if self._text_segmenter_factory is not None:
            return self._text_segmenter_factory
        if os.environ.get(TEXT_SEGMENT_ENV, "1").strip() == "0":
            return None
        if not self.assets.is_installed(MODEL):
            log.warning("text segmenter %s not installed; hand-made masks only", MODEL)
            return None
        path = self.assets.path(MODEL, "model.pt")
        return lambda: TextSegmenter(path)

    def _eraser_factory(self):
        """Loader for the generative eraser, or None when it is switched off or not installed.

        `COMIC_CLEAN_GENERATIVE=0` (Settings) keeps LaMa for everything."""
        from kutoon_engine.inpaint.generative import MODEL, GenerativeEraser

        if self._generative_factory is not None:
            return self._generative_factory
        if os.environ.get(CLEAN_GENERATIVE_ENV, "1").strip() == "0":
            return None
        if not self.assets.spec(MODEL).supported:  # MLX: Apple Silicon only
            return None
        if not self.assets.is_installed(MODEL):
            log.warning("generative eraser %s not installed; LaMa only", MODEL)
            return None
        model_dir = self.assets.path(MODEL, "")
        return lambda: GenerativeEraser(model_dir)

    def _lama(self):
        from kutoon_engine.inpaint.lama import LamaInpainter

        try:
            return LamaInpainter(self.assets.require("lama-fp32", "lama.onnx"))
        except AssetError as exc:
            raise JobFailure(ErrorCode.NOT_FOUND, str(exc)) from None

    def _clean_folder(self, layout: StripLayout) -> Path:
        """The chapter's clean images. Before any 去字 they start as copies of the originals, so a
        person can erase box by box or with the brush without running the automatic erase
        (AI is optional at every step)."""
        from kutoon_engine.inpaint.clean import CLEAN_DIR
        from kutoon_engine.review.store import DATA_DIR

        doc = self.store.load(layout)
        if doc.clean is not None:
            return Path(layout.root) / (doc.clean.folder or f"{DATA_DIR}/{CLEAN_DIR}")
        relative = f"{DATA_DIR}/{CLEAN_DIR}"
        folder = Path(layout.root) / relative
        folder.mkdir(parents=True, exist_ok=True)
        for s in layout.slices:
            target = folder / f"{Path(s.file).stem}.png"
            if not target.exists():
                Image.open(Path(layout.root) / s.file).convert("RGB").save(target)

        def start(current: ChapterRegions) -> ChapterRegions:
            if current.clean is None:
                current.clean = CleanInfo(ran_at=datetime.now(UTC), solid=0, inpainted=0, folder=relative)
            return current

        self.store.update(layout, start)
        return folder

    def start_clean_patch(
        self,
        path: str,
        mode: str,
        strokes: list[BrushStroke],
        color: str | None = None,
        translucent: bool | None = None,
    ) -> JobStatus:
        """Brush touch-up of the clean images: LaMa on the painted area, the original put back, or a colour."""
        from kutoon_engine.inpaint.patch import apply_patch, history

        layout = self.layout(path)
        folder = self._clean_folder(layout)
        # 智能去字 is Nano Banana only (user's choice, 2026-11-11): without it nothing is changed.
        nano = self._erasing() if mode == "smart" else None
        if mode == "smart" and nano is None:
            raise JobFailure(
                ErrorCode.NOT_CONFIGURED,
                "智能去字需要 AI 去字服务（Nano Banana 或千问），请先在 App 设置里填写 Gemini 或阿里云百炼的 API Key",
            )

        def run(ctx: JobContext) -> None:
            ctx.progress("patch", 0, 1)
            from kutoon_engine.inpaint.patch import NanoRejected, SmartUnclear

            probability = None
            if nano is not None and (factory := self._segmenter_factory()) is not None:
                try:
                    probability = factory().probability
                except Exception:
                    log.exception("text segmenter unavailable: Nano Banana unchecked")
            try:
                touched = apply_patch(layout, folder, mode, strokes, self._lama, color, translucent, nano, probability)
            except SmartUnclear as exc:
                raise JobFailure(ErrorCode.INVALID_REQUEST, str(exc)) from None
            except NanoRejected as exc:
                log.info("smart erase rejected: %s", exc)
                raise JobFailure(ErrorCode.UPSTREAM, str(exc)) from None
            except LLMRejected as exc:
                log.warning("smart erase: %s", exc)
                raise JobFailure(
                    ErrorCode.UPSTREAM,
                    f"{exc}，图片没有修改。这类画面可以改用右键「按颜色去发光字」或「用默认方式重新去字」",
                ) from None
            except LLMUnavailable as exc:
                log.warning("smart erase: Nano Banana failed: %s", exc)
                raise JobFailure(ErrorCode.UPSTREAM, f"AI 去字调用失败（{exc}），图片没有修改") from None
            if mode == "smart":
                log.info("smart erase applied to slices %s", touched)
            ctx.progress("save", 1, 1)
            if not touched:
                return

            def change(current):
                if current.clean is None:
                    return current
                info = current.clean.model_copy(
                    update={
                        "patches": current.clean.patches + 1,
                        "patched_at": datetime.now(UTC),
                        "undoable": len(history(folder)),
                    }
                )
                return current.model_copy(update={"clean": info})

            self.store.update(layout, change)

        return self.jobs.submit("patch", layout.root, run)

    def start_clean_restore(self, path: str, region_ids: list[str]) -> JobStatus:
        """Puts the original back in the boxes of `region_ids`, except where their letters are."""
        from kutoon_engine.inpaint.patch import history, restore_around_text

        layout = self.layout(path)
        folder = self._clean_folder(layout)

        def run(ctx: JobContext) -> None:
            ctx.progress("patch", 0, 1)
            doc = self.store.load(layout)
            boxes = [
                r.text_box or r.bubble_box
                for r in doc.regions
                if r.id in set(region_ids) and (r.text_box or r.bubble_box) is not None
            ]
            factory = self._segmenter_factory()
            segmenter = None
            if factory is not None:
                try:
                    segmenter = factory()
                except Exception:
                    log.exception("text segmenter unavailable; hand-made masks only")
            touched = restore_around_text(layout, folder, boxes, segmenter)
            ctx.progress("save", 1, 1)
            if not touched:
                raise JobFailure(ErrorCode.INVALID_REQUEST, "没有找到文字，框内没有可还原的地方")

            def change(current):
                if current.clean is None:
                    return current
                info = current.clean.model_copy(
                    update={
                        "patches": current.clean.patches + 1,
                        "patched_at": datetime.now(UTC),
                        "undoable": len(history(folder)),
                    }
                )
                return current.model_copy(update={"clean": info})

            self.store.update(layout, change)

        return self.jobs.submit("patch", layout.root, run)

    def start_sfx_look(self, path: str, region_ids: list[str] | None = None) -> JobStatus:
        """Ask Gemini how translated sound effects are drawn (arrangement, closest art style) where
        that is not known yet (drafted before it was asked), or for `region_ids` again. The
        translations are left as they are."""
        layout = self.layout(path)
        self._ai_gate(layout)
        language = self.settings_for(layout).source_language
        gemini = self._seeing()
        if gemini is None:
            raise JobFailure(
                ErrorCode.NOT_CONFIGURED,
                "没有可用的看图服务（在 App 设置里填写 Gemini 或阿里云百炼的 API Key），无法看图",
            )
        doc = self.store.load(layout)
        wanted = set(region_ids) if region_ids is not None else None
        todo = [
            r
            for r in doc.regions
            if is_sfx(r)
            and (r.text_box or r.bubble_box) is not None
            and (r.id in wanted if wanted is not None else (r.sfx_direction is None or r.sfx_style is None))
        ]

        def run(ctx: JobContext) -> None:
            reader = StripReader(layout)
            answers: dict[str, SfxAnswer] = {}
            done = [0]
            lock = threading.Lock()
            ctx.progress("look", 0, len(todo))

            def ask(region):
                close, scene = gemini_views(reader, region)
                try:
                    answer = gemini.look(close, scene, language)
                    log.info("Gemini look %s: %s", region.id, answer.full.replace("\n", " ")[:200])
                    return region.id, answer
                except (LLMUnavailable, LLMRejected) as exc:
                    log.warning("Gemini look %s failed: %s", region.id, exc)
                    return region.id, None
                finally:
                    with lock:
                        done[0] += 1
                        ctx.progress("look", done[0], len(todo))

            with ThreadPoolExecutor(max_workers=GEMINI_PARALLEL) as pool:
                for rid, answer in pool.map(ask, todo):
                    if answer is not None:
                        answers[rid] = answer

            def change(current):
                regions = []
                for r in current.regions:
                    a = answers.get(r.id)
                    if a is not None:
                        r = r.model_copy(
                            update={
                                "sfx_direction": a.direction or r.sfx_direction,
                                "sfx_style": a.style or r.sfx_style,
                            }
                        )
                    regions.append(r)
                return current.model_copy(update={"regions": regions})

            ctx.progress("save", len(todo), len(todo))
            self.store.update(layout, change)

        return self.jobs.submit("draft", layout.root, run)  # part of the draft: Gemini on the SFX

    def _locate(self, close, scene, language: str, region_id: str) -> tuple:
        """Where Gemini sees one SFX drawn (each place), or () without Gemini or on failure."""
        locator = self._seeing_for("gemini")
        if locator is None or getattr(locator, "vision_name", "gemini") != "gemini":
            return ()
        try:
            answer = locator.spots(close, scene, language)
        except (LLMUnavailable, LLMRejected) as exc:
            log.warning("spots %s failed: %s", region_id, exc)
            return ()
        log.info("spots %s: %s", region_id, answer.full.replace("\n", " ")[:300])
        return answer.spots

    def start_sfx_spots(self, path: str, region_ids: list[str]) -> JobStatus:
        """按原图位置重复: Gemini / Qwen find each place `region_ids` (sound effects) are drawn, and
        each becomes its own SFX region with the same translation. Drawn once: left as it is."""
        layout = self.layout(path)
        self._ai_gate(layout)
        language = self.settings_for(layout).source_language
        if self._seeing() is None:
            raise JobFailure(
                ErrorCode.NOT_CONFIGURED,
                "没有可用的看图服务（在 App 设置里填写 Gemini 或阿里云百炼的 API Key），无法看图",
            )
        wanted = set(region_ids)
        todo = [
            r
            for r in self.store.load(layout).regions
            if r.id in wanted and is_sfx(r) and (r.text_box or r.bubble_box) is not None
        ]
        if not todo:
            raise JobFailure(ErrorCode.INVALID_REQUEST, "只有拟声词可以按原图位置重复")

        def run(ctx: JobContext) -> None:
            reader = StripReader(layout)
            found: dict[str, tuple] = {}
            for i, region in enumerate(todo):
                ctx.progress("look", i, len(todo))
                service = self._seeing_for("gemini")  # Qwen places them badly (llm/qwen.py)
                close, scene = gemini_views(reader, region)
                try:
                    answer = service.spots(close, scene, language)
                except (LLMUnavailable, LLMRejected) as exc:
                    raise JobFailure(ErrorCode.UPSTREAM, f"看图没有完成：{exc}") from None
                log.info("spots %s: %s", region.id, answer.full.replace("\n", " ")[:300])
                if answer.spots:
                    found[region.id] = (answer.spots, close_frame(reader, region))
            if not found:
                raise JobFailure(ErrorCode.INVALID_REQUEST, "看图只找到一处，没有拆分")
            ctx.progress("save", len(todo), len(todo))

            def change(current):
                regions = []
                for r in current.regions:
                    if r.id in found:
                        spots, frame = found[r.id]
                        regions.extend(split_at_spots(r, spots, frame))
                    else:
                        regions.append(r)
                return current.model_copy(update={"regions": regions})

            self.store.update(layout, change)

        return self.jobs.submit("draft", layout.root, run)

    def start_clean_regions(self, path: str, region_ids: list[str], method: str) -> JobStatus:
        """Set how 去字 erases `region_ids` (auto / nano_banana) and erase them again now, from the
        original, into the current clean images (undoable like a brush touch-up). Before the first
        去字 it only records the choice."""
        from kutoon_engine.inpaint.clean import SliceCanvas, _text_area, clean_chapter
        from kutoon_engine.inpaint.lama import LamaInpainter
        from kutoon_engine.inpaint.patch import CleanCanvas, backup, clean_path, history

        layout = self.layout(path)
        # Before the first 去字 the clean images start as copies of the originals.
        folder = self._clean_folder(layout)
        wanted = None if method == "auto" else method
        if wanted == "nano_banana" and self._erasing() is None:
            raise JobFailure(
                ErrorCode.NOT_CONFIGURED,
                "没有可用的 AI 去字服务（在 App 设置里填写 Gemini 或阿里云百炼的 API Key），无法用 AI 重画去字",
            )

        def run(ctx: JobContext) -> None:
            ctx.progress("clean", 0, 1)

            def mark(current):
                regions = [
                    r.model_copy(update={"clean_method": wanted}) if r.id in set(region_ids) else r
                    for r in current.regions
                ]
                return current.model_copy(update={"regions": regions})

            doc = self.store.update(layout, mark)
            todo = [r for r in doc.regions if r.id in set(region_ids) and _text_area(r) is not None]
            if not todo or folder is None:
                return
            try:
                erased, _report = clean_chapter(
                    layout,
                    todo,
                    lambda: LamaInpainter(self.assets.require("lama-fp32", "lama.onnx")),
                    lambda d, t: ctx.progress("clean", d, t),
                    self._eraser_factory(),
                    self._segmenter_factory(),
                    self._erasing,
                    doc.regions,
                    force=True,
                )
            finally:
                release_mlx()
            canvas = CleanCanvas(layout, folder)
            # Other regions' text is theirs: its erased state in the clean images stays (a box drawn
            # over a bubble used to paste that bubble's original letters back, 1화 않아서요).
            others = [a for r in doc.regions if r.id not in set(region_ids) and (a := _text_area(r)) is not None]
            touched = set()
            for r in todo:
                x0, y0, x1, y1 = (round(v) for v in _text_area(r))
                m = 48  # the erase may reach a little past the box (halo, feathering)
                cx0, cy0 = max(0, x0 - m), max(0, y0 - m)
                cx1, cy1 = min(layout.width, x1 + m), min(layout.height, y1 + m)
                new = erased.crop(cy0, cy1, cx0, cx1)
                original = SliceCanvas(layout).crop(cy0, cy1, cx0, cx1)
                changed = (np.abs(new.astype(np.int16) - original.astype(np.int16)).max(axis=2) > 0).astype(np.uint8)
                box = np.zeros_like(changed)
                box[y0 - cy0 : y1 - cy0, x0 - cx0 : x1 - cx0] = 1
                mask = np.maximum(changed, box)
                for ox0, oy0, ox1, oy1 in others:
                    fx0, fy0 = max(0, round(ox0) - cx0), max(0, round(oy0) - cy0)
                    fx1, fy1 = min(cx1 - cx0, round(ox1) - cx0), min(cy1 - cy0, round(oy1) - cy0)
                    if fx1 > fx0 and fy1 > fy0:
                        mask[fy0:fy1, fx0:fx1] = 0
                mask = mask * 255
                touched.update(canvas.touched(cy0, cy1))
                canvas.paste(cy0, cx0, new, mask)
            files = sorted(touched)
            backup(folder, [clean_path(folder, layout.slices[i].file) for i in files])
            canvas.save_slices(files)
            ctx.progress("save", 1, 1)

            def change(current):
                if current.clean is None:
                    return current
                info = current.clean.model_copy(
                    update={
                        "patches": current.clean.patches + 1,
                        "patched_at": datetime.now(UTC),
                        "undoable": len(history(folder)),
                    }
                )
                return current.model_copy(update={"clean": info})

            self.store.update(layout, change)

        return self.jobs.submit("patch", layout.root, run)

    def undo_clean_patch(self, path: str) -> ChapterRegions:
        """Puts back the clean images as they were before the newest touch-up."""
        from kutoon_engine.inpaint.patch import history, undo_last

        layout = self.layout(path)
        folder = self._clean_folder(layout)
        if not undo_last(folder):
            raise JobFailure(ErrorCode.INVALID_REQUEST, "没有可以撤销的修补")

        def change(current):
            if current.clean is None:
                return current
            info = current.clean.model_copy(
                update={
                    "patches": max(0, current.clean.patches - 1),
                    "patched_at": datetime.now(UTC),
                    "undoable": len(history(folder)),
                }
            )
            return current.model_copy(update={"clean": info})

        return self.store.update(layout, change)
