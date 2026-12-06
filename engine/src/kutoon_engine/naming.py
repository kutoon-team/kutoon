"""Chapter folder names in the reader's language, for the 译图 output (user 2026-11-07:
"生成译图文件夹的时候，顺便帮我把文件夹的名字也翻译").

Chapter folders follow a handful of patterns (1화, 제3화, 외전 2화, 프롤로그, 第3話, Chapter 7), so
they are translated by rule, not by a model. A name that still holds Hangul afterwards keeps its
original form: a half-translated folder name is worse than none. Mirrored in EngineKit
`ExportNaming`; both are tested against `shared/fixtures/export_names.json`.
"""

from __future__ import annotations

import re

_HANGUL = re.compile(r"[가-힣]")

#: Whole words (longest first), simplified Chinese.
_WORDS = [
    ("특별외전", "特别外传"),
    ("최종화", "最终话"),
    ("프롤로그", "序章"),
    ("에필로그", "尾声"),
    ("번외편", "番外篇"),
    ("특별편", "特别篇"),
    ("외전", "外传"),
    ("후기", "后记"),
    ("휴재", "休刊"),
    ("공지", "公告"),
    ("완결", "完结"),
]

#: Simplified → traditional for the few characters above (the targets' scripts).
_TRADITIONAL = str.maketrans({"话": "話", "传": "傳", "声": "聲", "后": "後", "别": "別", "终": "終", "结": "結"})

_PATTERNS = [
    (re.compile(r"시즌\s*(\d+)"), r"第\1季"),
    (re.compile(r"제\s*(\d+)\s*화"), r"第\1话"),
    (re.compile(r"(\d+)\s*화"), r"第\1话"),
    (re.compile(r"(\d+)\s*부"), r"第\1部"),
    (re.compile(r"(\d+)\s*권"), r"第\1卷"),
    (re.compile(r"第\s*(\d+)\s*[話话]"), r"第\1话"),
    (re.compile(r"\b(?:chapter|chap|ch|episode|ep)\.?\s*(\d+)\b", re.I), r"第\1话"),
]

#: A leading ordering number ("1_1화", "12-12화") is dropped when the rest carries its own number.
_PREFIX = re.compile(r"^(\d+)[_\-. ]+(?=.*\d)")


def export_name(title: str, target: str = "zh-Hans") -> str:
    """The chapter's folder name under 译图."""
    name = _PREFIX.sub("", title.strip())
    for word, zh in _WORDS:
        name = name.replace(word, zh)
    for pattern, repl in _PATTERNS:
        name = pattern.sub(repl, name)
    name = re.sub(r"\s+", " ", name).strip()
    if not name or _HANGUL.search(name):
        return title
    if target != "zh-Hans":
        name = name.translate(_TRADITIONAL)
    return name
