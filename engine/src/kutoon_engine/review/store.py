"""Per-chapter region file with atomic writes and optimistic concurrency."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from kutoon_engine.schemas import ChapterRegions, StripLayout

DATA_DIR = ".comic_translate"
REGIONS_FILE = "regions.json"


class RevisionConflict(Exception):
    def __init__(self, current: ChapterRegions) -> None:
        super().__init__(f"stale revision; current is {current.revision}")
        self.current = current


def layout_hash(layout: StripLayout) -> str:
    """Fingerprint of the slice files (names, pixel sizes, byte sizes) in order."""
    root = Path(layout.root)
    parts = []
    for s in layout.slices:
        try:
            size = (root / s.file).stat().st_size
        except OSError:
            size = -1
        parts.append([s.file, s.width, s.height, size])
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()[:16]


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _filled(doc: ChapterRegions) -> ChapterRegions:
    """An SFX read (from the picture, or by the handwriting model) before the reading was also
    written as the source text (the OCR had found none): the reading fills the source, as now."""
    for i, r in enumerate(doc.regions):
        reading = r.sfx_reading or r.sfx_read
        if reading and not (r.source_text or "").strip():
            doc.regions[i] = r.model_copy(update={"source_text": reading})
    return doc


class RegionStore:
    """Serializes all reads-modify-writes per chapter folder within this engine process."""

    def __init__(self) -> None:
        self._locks: dict[Path, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, root: Path) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(root, threading.Lock())

    @staticmethod
    def path(root: Path) -> Path:
        return root / DATA_DIR / REGIONS_FILE

    @staticmethod
    def empty(layout: StripLayout) -> ChapterRegions:
        return ChapterRegions(revision=0, layout_hash=layout_hash(layout), detection=None, regions=[], suppressed=[])

    def load(self, layout: StripLayout) -> ChapterRegions:
        path = self.path(Path(layout.root))
        if not path.exists():
            return self.empty(layout)
        return _filled(ChapterRegions.model_validate_json(path.read_text(encoding="utf-8")))

    def update(
        self,
        layout: StripLayout,
        change: Callable[[ChapterRegions], ChapterRegions],
        base_revision: int | None = None,
    ) -> ChapterRegions:
        """Load, apply `change`, bump the revision and write atomically.

        With `base_revision`, raise `RevisionConflict` unless it matches what is on disk.
        """
        root = Path(layout.root)
        with self._lock(root):
            current = self.load(layout)
            if base_revision is not None and base_revision != current.revision:
                raise RevisionConflict(current)
            updated = change(current.model_copy(deep=True))
            updated.revision = current.revision + 1
            updated.layout_hash = layout_hash(layout)
            text = updated.model_dump_json(by_alias=True, indent=1)
            _atomic_write(self.path(root), text)
            return updated
