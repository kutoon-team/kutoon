"""Where a series glossary lives and how it is written."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from kutoon_engine.review.store import DATA_DIR, RevisionConflict, _atomic_write
from kutoon_engine.schemas import Glossary

GLOSSARY_FILE = "glossary.json"
#: Folder names that hold one version of a chapter (raw scans, a reference scanlation, …).
VERSION_DIRS = {"raw", "raws", "ref", "原图", "生肉"}


def _chapter_dir(chapter: Path) -> Path:
    return chapter.parent if chapter.name.lower() in VERSION_DIRS else chapter


def series_root(chapter: str | Path) -> Path:
    """`<series>/<chapter>[/raw]` -> `<series>`: the glossary is shared by sibling chapters."""
    return _chapter_dir(Path(chapter).resolve()).parent


def chapter_key(chapter: str | Path) -> str:
    """Stable id of a chapter inside its series, e.g. "第01话".

    The version folder (raw/, ref/…) is not part of it: `<series>/第01话/raw` and a copy laid out as
    `<series>/第01话` are the same chapter, so its extraction and minors check carry over.
    """
    path = Path(chapter).resolve()
    return _chapter_dir(path).relative_to(series_root(path)).as_posix()


def normalize_chapter_key(key: str) -> str:
    """Keys written before 2026-11-04 included the version folder ("第01话/raw")."""
    head, _, last = key.rpartition("/")
    return head if head and last.lower() in VERSION_DIRS else key


class GlossaryConflict(RevisionConflict):
    pass


class GlossaryStore:
    def __init__(self) -> None:
        self._locks: dict[Path, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, root: Path) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(root, threading.Lock())

    @staticmethod
    def path(root: Path) -> Path:
        return root / DATA_DIR / GLOSSARY_FILE

    def load(self, root: Path) -> Glossary:
        path = self.path(root)
        if not path.exists():
            return Glossary()
        glossary = Glossary.model_validate_json(path.read_text(encoding="utf-8"))
        glossary.chapters = {normalize_chapter_key(k): v for k, v in glossary.chapters.items()}
        return glossary

    def update(self, root: Path, change: Callable[[Glossary], Glossary], base_revision: int | None = None) -> Glossary:
        with self._lock(root):
            current = self.load(root)
            if base_revision is not None and base_revision != current.revision:
                raise GlossaryConflict(current)  # type: ignore[arg-type]
            updated = change(current.model_copy(deep=True))
            updated.revision = current.revision + 1
            _atomic_write(self.path(root), updated.model_dump_json(by_alias=True, indent=1))
            return updated
