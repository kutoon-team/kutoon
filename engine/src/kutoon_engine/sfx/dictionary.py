"""Per-language SFX dictionary: a built-in list shipped with the engine plus the user's own entries.

Shared by every work in that language (user decision 2026-11-05: SFX are a property of the
language, not of a series). User entries live in `<user data>/sfx/<language>.json` and survive
reinstalls. One SFX can have several renderings (하아 → 哈啊 / 呻吟……): each (ko, zh) pair is
an entry; the reviewer picks one per drawing, the polish gets them all and picks by context.

Snapping: the handwriting model is often one letter off (춉 for 츕, 덥썩 for 덥석). A reading
that is not in the dictionary but has a single clearly-closest entry is replaced by it. On the
29 test SFX of 第01话 this took exact readings from 15 to 21 (one wrong snap).
"""

from __future__ import annotations

import os
import re
import sys
import threading
from collections.abc import Callable
from importlib import resources
from pathlib import Path

from kutoon_engine.language import convert_any
from kutoon_engine.review.store import _atomic_write
from kutoon_engine.schemas import (
    SfxDelete,
    SfxDictionaryState,
    SfxEntry,
    SfxKey,
    SfxOp,
    SfxOrigin,
    SfxUpsert,
    SfxUserFile,
)

USER_DATA_ENV = "COMIC_USER_DATA_DIR"
#: Snap only when the best entry is this similar (jamo level) and strictly better than the next.
SNAP_MIN_SIMILARITY = 0.6
_PUNCT = re.compile(r"[\s.…!\-~,·?]")


class SfxEditError(ValueError):
    pass


class SfxConflict(Exception):
    def __init__(self, current: SfxDictionaryState) -> None:
        super().__init__(f"stale revision; current is {current.revision}")
        self.current = current


def app_support_dir() -> Path:
    """`~/Library/Application Support/Kutoon` (macOS) or `%APPDATA%\\Kutoon` (Windows). Data an
    earlier build kept under the old name (`ComicTranslate`) is still found there until the app
    moves it."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path.home() / "Library" / "Application Support"
    current, legacy = base / "Kutoon", base / "ComicTranslate"
    return legacy if not current.exists() and legacy.exists() else current


def user_data_dir() -> Path:
    """The user's own data (not models): the app support folder."""
    override = os.environ.get(USER_DATA_ENV)
    if override:
        return Path(override).expanduser()
    return app_support_dir()


def _jamo(text: str) -> list:
    out: list = []
    for ch in _PUNCT.sub("", text or ""):
        code = ord(ch) - 0xAC00
        if 0 <= code < 11172:
            out += [code // 588, 100 + (code % 588) // 28, 200 + code % 28]
        else:
            out.append(ch)
    return out


def jamo_similarity(a: str, b: str) -> float:
    """1 - edit distance over letters (Hangul syllables split into initial, vowel, final)."""
    x, y = _jamo(a), _jamo(b)
    if not x and not y:
        return 1.0
    prev = list(range(len(y) + 1))
    for i in range(1, len(x) + 1):
        cur = [i] + [0] * len(y)
        for j in range(1, len(y) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x[i - 1] != y[j - 1]))
        prev = cur
    return 1 - prev[-1] / max(len(x), len(y))


def core(text: str) -> str:
    """The letters of an SFX without trailing dots or marks (하아… -> 하아)."""
    return _PUNCT.sub("", text or "")


def key(language: str, text: str) -> str:
    """What two spellings of one SFX share: its letters (`core`); in Japanese also the same in
    hiragana and katakana (どきどき = ドキドキ) and without a final small tsu or long mark (ドンッ)."""
    letters = core(text)
    if language != "ja":
        return letters
    letters = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in letters)
    return letters.rstrip("ッー") or letters


def builtin_entries(language: str) -> list[SfxEntry]:
    try:
        raw = resources.files(__package__).joinpath(f"{language}.tsv").read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    entries = []
    for line in raw.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        entries.append(
            SfxEntry(ko=parts[0], zh=parts[1], meaning=parts[2] if len(parts) > 2 else "", origin=SfxOrigin.BUILTIN)
        )
    return entries


class SfxDictionaryStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or (user_data_dir() / "sfx")
        self._lock = threading.Lock()

    def path(self, language: str) -> Path:
        return self.root / f"{language}.json"

    def _user(self, language: str) -> SfxUserFile:
        path = self.path(language)
        if not path.exists():
            return SfxUserFile(language=language)
        data = SfxUserFile.model_validate_json(path.read_text(encoding="utf-8"))
        return data.model_copy(update={"schema_version": 2})  # v1 files read the same (one rendering each)

    def state(self, language: str) -> SfxDictionaryState:
        user = self._user(language)
        hidden = {(h.ko, h.zh) for h in user.hidden}
        entries: list[SfxEntry] = []
        seen: set[tuple[str, str]] = set()
        for e in reversed(user.entries):  # most recently used first
            if (e.ko, e.zh) not in seen:
                seen.add((e.ko, e.zh))
                entries.append(e.model_copy(update={"origin": SfxOrigin.USER}))
        for e in builtin_entries(language):
            if (e.ko, e.zh) not in seen and (e.ko, e.zh) not in hidden:
                seen.add((e.ko, e.zh))
                entries.append(e)
        return SfxDictionaryState(language=language, revision=user.revision, entries=entries)

    def edit(self, language: str, base_revision: int, ops: list[SfxOp]) -> SfxDictionaryState:
        with self._lock:
            user = self._user(language)
            if base_revision != user.revision:
                raise SfxConflict(self.state(language))
            entries = list(user.entries)
            hidden = [(h.ko, h.zh) for h in user.hidden]
            builtin = {(e.ko, e.zh) for e in builtin_entries(language)}
            for op in ops:
                ko = core(op.ko) or op.ko.strip()
                if isinstance(op, SfxUpsert):
                    zh = convert_any(op.zh.strip(), "zh-Hans") or ""  # kept in simplified; converted per work
                    if not zh:
                        raise SfxEditError("中文译法不能为空")
                    previous = next((e for e in entries if (e.ko, e.zh) == (ko, zh)), None)
                    meaning = op.meaning.strip() or (previous.meaning if previous else "")
                    if not meaning:
                        meaning = next((e.meaning for e in builtin_entries(language) if (e.ko, e.zh) == (ko, zh)), "")
                    entries = [e for e in entries if (e.ko, e.zh) != (ko, zh)]
                    entries.append(SfxEntry(ko=ko, zh=zh, meaning=meaning, origin=SfxOrigin.USER))  # latest last
                    hidden = [h for h in hidden if h != (ko, zh)]
                elif isinstance(op, SfxDelete):
                    targets = {(e.ko, e.zh) for e in self.state(language).entries if e.ko == ko}
                    targets |= {(e.ko, e.zh) for e in entries if e.ko == ko}
                    if op.zh is not None:
                        targets = {t for t in targets if t[1] == op.zh.strip()}
                    if not targets:
                        raise SfxEditError(f"词表里没有「{ko}」{'→「' + op.zh + '」' if op.zh else ''}")
                    entries = [e for e in entries if (e.ko, e.zh) not in targets]
                    hidden += [t for t in targets if t in builtin and t not in hidden]
            updated = user.model_copy(
                update={
                    "entries": entries,
                    "hidden": [SfxKey(ko=k, zh=z) for k, z in hidden],
                    "revision": user.revision + 1,
                }
            )
            _atomic_write(self.path(language), updated.model_dump_json(by_alias=True, indent=1))
        return self.state(language)

    def lookup(self, language: str) -> Callable[[str], list[SfxEntry]]:
        """ko -> its renderings (the user's most recent first), ignoring trailing dots and marks."""
        table: dict[str, list[SfxEntry]] = {}
        for e in self.state(language).entries:
            table.setdefault(key(language, e.ko), []).append(e)
        return lambda text: table.get(key(language, text), [])

    def snap(self, language: str, reading: str | None) -> str | None:
        """The dictionary spelling closest to `reading` when it is clearly the one meant."""
        if not reading or language != "ko":  # spelling distance is measured on Hangul letters
            return reading
        letters = core(reading)
        entries = self.state(language).entries
        if any(core(e.ko) == letters for e in entries):
            return reading
        scored = sorted(((jamo_similarity(letters, core(e.ko)), core(e.ko)) for e in entries), reverse=True)
        if not scored:
            return reading
        best, word = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else 0.0
        if best >= SNAP_MIN_SIMILARITY and best > runner_up:
            tail = reading[len(reading.rstrip(".…!~?- ")) :]
            return word + tail
        return reading
