"""A work (series) as a list of chapters with their progress, for the library and batch runs."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from kutoon_engine.glossary.store import VERSION_DIRS, GlossaryStore, chapter_key, normalize_chapter_key, series_root
from kutoon_engine.naming import export_name
from kutoon_engine.review.store import DATA_DIR, REGIONS_FILE
from kutoon_engine.schemas import ChapterRegions, ChapterSummary, MinorFlag, RegionKind, SeriesState
from kutoon_engine.strip.layout import IMAGE_SUFFIXES, natural_key
from kutoon_engine.work import WorkStore

EXPORT_DIR = "译图"
SKIP_DIRS = {EXPORT_DIR, DATA_DIR}


def _images(folder: Path) -> int:
    try:
        return sum(
            1
            for p in folder.iterdir()
            if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in IMAGE_SUFFIXES
        )
    except OSError:
        return 0


def resolve_root(path: Path) -> Path:
    """The work folder: `path` itself when it holds chapter folders, else the work of a chapter."""
    path = path.expanduser().resolve()
    if _images(path) > 0 or path.name.lower() in VERSION_DIRS:
        return series_root(path)
    return path


def discover(root: Path) -> list[Path]:
    """Chapter folders of a work, in natural order: `<root>/<ch>` with images, or `<root>/<ch>/raw`."""
    chapters: list[Path] = []
    for folder in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: natural_key(p.name)):
        if folder.name.startswith(".") or folder.name in SKIP_DIRS or folder.name.lower() in VERSION_DIRS:
            continue
        if _images(folder) > 0:
            chapters.append(folder)
            continue
        for version in sorted(VERSION_DIRS):
            if version in {"ref"}:
                continue
            sub = folder / version
            if sub.is_dir() and _images(sub) > 0:
                chapters.append(sub)
                break
    return chapters


def _is_sfx(r) -> bool:
    return r.kind is RegionKind.SFX


def summarize(root: Path, chapter: Path, glossaries: GlossaryStore, target: str = "zh-Hans") -> ChapterSummary:
    key = chapter_key(chapter)
    title = chapter.parent.name if chapter.name.lower() in VERSION_DIRS else chapter.name
    file = chapter / DATA_DIR / REGIONS_FILE
    doc = ChapterRegions.model_validate_json(file.read_text(encoding="utf-8")) if file.exists() else None
    checks = glossaries.load(root).chapters
    check = checks.get(normalize_chapter_key(key))
    name = export_name(title, target)
    exported = None
    # The translated folder name; the original one for chapters exported before names were translated.
    for folder in dict.fromkeys((name, title)):
        export = root / EXPORT_DIR / folder
        if export.is_dir() and _images(export) > 0:
            exported = datetime.fromtimestamp(export.stat().st_mtime, UTC)
            break
    regions = doc.regions if doc else []
    pending = sum(
        1
        for r in regions
        # As the editor counts them: a guessed translation, a note, or nothing once polish ran (not
        # translated yet is not waiting for a person).
        if (
            _is_sfx(r)
            and not r.translation_edited
            and ((r.sfx_guessed and r.translation) or r.polish_note or (r.translation is None and doc.polish))
        )
        or r.sfx_hint  # a suggestion waits for a person's decision
    )
    return ChapterSummary(
        path=str(chapter),
        key=key,
        title=title,
        export_name=name,
        images=_images(chapter),
        detected=bool(doc and (doc.detection is not None or doc.regions)),
        regions=len(regions),
        reviewed=bool(doc and doc.reviewed_at),
        ocr=bool(doc and doc.ocr),
        glossary=check is not None,
        minor_hit=bool(check and check.minor is MinorFlag.HIT),
        draft=bool(doc and doc.draft),
        polish=bool(doc and doc.polish),
        clean=bool(doc and doc.clean),
        exported_at=exported,
        pending_sfx=pending,
    )


def series_state(path: str) -> SeriesState:
    root = resolve_root(Path(path))
    glossaries = GlossaryStore()
    target = WorkStore().load(root)[0].target_language
    chapters = [summarize(root, c, glossaries, target) for c in discover(root)]
    return SeriesState(series_root=str(root), title=root.name, chapters=chapters)
