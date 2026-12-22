"""Per-work settings (languages), stored next to the glossary."""

from __future__ import annotations

import threading
from pathlib import Path

from kutoon_engine.language import DEFAULT_SOURCE, DEFAULT_TARGET, SOURCES, TARGETS, Language, unsupported_reason
from kutoon_engine.review.store import DATA_DIR, RevisionConflict, _atomic_write
from kutoon_engine.schemas import LanguageOption, TypesetDefaults, WorkSettings, WorkSettingsState

WORK_FILE = "work.json"


def _option(lang: Language) -> LanguageOption:
    return LanguageOption(code=lang.code, name=lang.name, supported=lang.supported, ai=lang.ai)


class WorkConflict(RevisionConflict):
    pass


class WorkSettingsError(ValueError):
    pass


class WorkStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()

    @staticmethod
    def path(series_root: Path) -> Path:
        return series_root / DATA_DIR / WORK_FILE

    def load(self, series_root: Path) -> tuple[WorkSettings, bool]:
        path = self.path(series_root)
        if not path.exists():
            return WorkSettings(source_language=DEFAULT_SOURCE, target_language=DEFAULT_TARGET), False
        return WorkSettings.model_validate_json(path.read_text(encoding="utf-8")), True

    def state(self, series_root: Path) -> WorkSettingsState:
        settings, saved = self.load(series_root)
        return WorkSettingsState(
            settings=settings,
            saved=saved,
            sources=[_option(lang) for lang in SOURCES.values()],
            targets=[_option(lang) for lang in TARGETS.values()],
        )

    def save_typeset(self, series_root: Path, base_revision: int, defaults: TypesetDefaults) -> WorkSettingsState:
        with self._lock:
            current, _ = self.load(series_root)
            if base_revision != current.revision:
                raise WorkConflict(current)  # type: ignore[arg-type]
            updated = current.model_copy(update={"revision": current.revision + 1, "typeset_defaults": defaults})
            _atomic_write(self.path(series_root), updated.model_dump_json(by_alias=True, indent=1))
        return self.state(series_root)

    def save(
        self, series_root: Path, base_revision: int, source: str, target: str, workflow: str | None = None
    ) -> WorkSettingsState:
        reason = unsupported_reason(source, target)
        if reason:
            raise WorkSettingsError(reason)
        with self._lock:
            current, _ = self.load(series_root)
            if base_revision != current.revision:
                raise WorkConflict(current)  # type: ignore[arg-type]
            change = {"revision": current.revision + 1, "source_language": source, "target_language": target}
            if workflow is not None:
                change["workflow"] = workflow
            from kutoon_engine.language import SOURCES

            if not SOURCES[source].ai:
                change["workflow"] = "manual"  # no AI pipeline for this language yet
            updated = current.model_copy(update=change)
            _atomic_write(self.path(series_root), updated.model_dump_json(by_alias=True, indent=1))
        return self.state(series_root)
