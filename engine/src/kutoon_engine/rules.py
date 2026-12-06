"""Per-work replacement rules applied to final translations after polishing ("post_dict")."""

from __future__ import annotations

import re
import threading
from pathlib import Path

from kutoon_engine.review.store import DATA_DIR, RevisionConflict, _atomic_write
from kutoon_engine.schemas import ReplaceRule, SeriesRules

RULES_FILE = "rules.json"


class RulesConflict(RevisionConflict):
    pass


def apply_rules(text: str | None, rules: list[ReplaceRule]) -> str | None:
    """Every enabled rule in order; plain rules replace literally, regex rules with groups."""
    if not text:
        return text
    for rule in rules:
        if not rule.enabled:
            continue
        if rule.regex:
            # `$1` group references, as in the app's find/replace (NSRegularExpression syntax).
            template = re.sub(r"\$(\d+)", r"\\g<\1>", rule.replace.replace("\\", "\\\\"))
            text = re.sub(rule.find, template, text)
        else:
            text = text.replace(rule.find, rule.replace)
    return text


class RulesStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()

    @staticmethod
    def path(series_root: Path) -> Path:
        return series_root / DATA_DIR / RULES_FILE

    def load(self, series_root: Path) -> SeriesRules:
        path = self.path(series_root)
        if not path.exists():
            return SeriesRules()
        return SeriesRules.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, series_root: Path, base_revision: int, rules: list[ReplaceRule]) -> SeriesRules:
        with self._lock:
            current = self.load(series_root)
            if base_revision != current.revision:
                raise RulesConflict(current)  # type: ignore[arg-type]
            updated = SeriesRules(revision=current.revision + 1, rules=rules)
            _atomic_write(self.path(series_root), updated.model_dump_json(by_alias=True, indent=1))
            return updated
