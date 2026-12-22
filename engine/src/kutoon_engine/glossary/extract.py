"""Extract characters, terms and forms of address from one chapter with DeepSeek, then merge.

Prompt structure follows novel_translate's cast extraction (known tables + this chapter's text,
report only what is new, JSON out), adapted to Korean webtoons translated into Chinese.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from kutoon_engine.glossary.prompts import system
from kutoon_engine.llm import ChatClient
from kutoon_engine.schemas import (
    ChapterCheck,
    Gender,
    Glossary,
    GlossaryAddress,
    GlossaryAlias,
    GlossaryCharacter,
    GlossaryTerm,
    MinorFlag,
    RegionKind,
    ReviewRegion,
    TermType,
)
from kutoon_engine.script import letters_of
from kutoon_engine.translate.prompts import source_key

# Forms of address and kinship/job titles are not names: attached as an alias they would turn
# every 오빠 / 사장님 in the series into one person (novel_translate's 嫂子 incident).
GENERIC_ADDRESSES = {
    "오빠",
    "언니",
    "형",
    "누나",
    "형님",
    "누님",
    "선배",
    "선배님",
    "후배",
    "사장",
    "사장님",
    "대표",
    "대표님",
    "회장님",
    "아저씨",
    "아줌마",
    "아가씨",
    "아빠",
    "엄마",
    "아버지",
    "어머니",
    "할머니",
    "할아버지",
    "자기",
    "자기야",
    "여보",
    "당신",
    "선생님",
    "교수님",
    "실장님",
    "팀장님",
    "부장님",
    "과장님",
    "주인님",
    "아가",
    "애기",
}

_KIND_LABEL = {RegionKind.BUBBLE: "对白", RegionKind.TEXT: "文字", RegionKind.SFX: "拟声"}
_GENDER = {"男": Gender.MALE, "女": Gender.FEMALE}


def _rekey(value, old: str, new: str):
    """`value` with every `old` key renamed `new` (the Japanese prompt says "ja" where the
    glossary stores a source spelling as "ko")."""
    if isinstance(value, dict):
        return {(new if k == old else k): _rekey(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_rekey(v, old, new) for v in value]
    return value


def chapter_lines(regions: list[ReviewRegion], language: str = "ko") -> list[str]:
    """Numbered source lines in reading order (sound effects carry no names and are left out; a
    suggested one may be a name, as a caller's on a phone screen, so it is kept)."""
    lines = []
    for number, region in enumerate(regions, 1):
        text = (region.source_text or "").strip()
        if not text or region.kind is RegionKind.SFX or not letters_of(language).search(text):
            continue
        lines.append(f"[{number}]（{_KIND_LABEL[region.kind]}）" + text.replace("\n", " "))
    return lines


def known_tables(glossary: Glossary, language: str = "ko") -> str:
    by_id = {c.id: c for c in glossary.characters}
    people = [
        {
            "ko": c.ko,
            "zh": c.zh,
            "gender": {"m": "男", "f": "女"}.get(c.gender.value, "未知"),
            "role": c.role,
            "aliases": [a.model_dump() for a in c.aliases],
        }
        for c in glossary.characters
    ]
    terms = [{"ko": t.ko, "zh": t.zh, "type": t.type.value} for t in glossary.terms]
    addresses = [
        {"from": by_id[a.from_id].ko, "to": by_id[a.to_id].ko, "ko": a.ko, "zh": a.zh}
        for a in glossary.addresses
        if a.from_id in by_id and a.to_id in by_id
    ]
    key = source_key(language)
    dump = lambda v: json.dumps(_rekey(v, "ko", key), ensure_ascii=False)  # noqa: E731
    return f"【已知人物】{dump(people)}\n【已知术语】{dump(terms)}\n【已知称呼】{dump(addresses)}"


def build_user_message(glossary: Glossary, regions: list[ReviewRegion], language: str = "ko") -> str:
    return known_tables(glossary, language) + "\n\n【本话原文】\n" + "\n".join(chapter_lines(regions, language))


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _clean(text: object) -> str:
    return str(text or "").strip().strip('"“”')


def _objects(value: object) -> list[dict]:
    """Model lists sometimes contain bare strings instead of objects: keep only the objects."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _alias_ok(ko: str, zh: str, own: str) -> bool:
    return bool(ko and zh) and ko != own and ko not in GENERIC_ADDRESSES


def merge(glossary: Glossary, result: dict, chapter: str) -> Glossary:
    """Apply one extraction result. Locked (human-edited) entries are never changed."""
    g = glossary.model_copy(deep=True)

    def find(ko: str) -> GlossaryCharacter | None:
        ko = _clean(ko)
        for c in g.characters:
            if c.ko == ko or any(a.ko == ko for a in c.aliases):
                return c
        return None

    for item in _objects(result.get("new_characters")):
        ko, zh = _clean(item.get("ko")), _clean(item.get("zh"))
        if not ko or not zh or find(ko):
            continue
        aliases = [
            GlossaryAlias(ko=_clean(a.get("ko")), zh=_clean(a.get("zh")))
            for a in _objects(item.get("aliases"))
            if _alias_ok(_clean(a.get("ko")), _clean(a.get("zh")), ko)
        ]
        g.characters.append(
            GlossaryCharacter(
                id=_new_id("c"),
                ko=ko,
                zh=zh,
                gender=_GENDER.get(_clean(item.get("gender")), Gender.UNKNOWN),
                role=_clean(item.get("role"))[:40],
                aliases=aliases,
                first_chapter=chapter,
            )
        )

    for item in _objects(result.get("gender_updates")):
        c = find(item.get("ko"))
        gender = _GENDER.get(_clean(item.get("gender")))
        if c and not c.locked and gender and c.gender is Gender.UNKNOWN:
            c.gender = gender

    for item in _objects(result.get("alias_updates")):
        c = find(item.get("ko"))
        if not c or c.locked:
            continue
        for a in _objects(item.get("aliases")):
            ko, zh = _clean(a.get("ko")), _clean(a.get("zh"))
            if _alias_ok(ko, zh, c.ko) and not find(ko):
                c.aliases.append(GlossaryAlias(ko=ko, zh=zh))

    known_terms = {t.ko for t in g.terms}
    for item in _objects(result.get("new_terms")):
        ko, zh = _clean(item.get("ko")), _clean(item.get("zh"))
        if not ko or not zh or ko in known_terms or find(ko):
            continue
        try:
            kind = TermType(_clean(item.get("type")))
        except ValueError:
            kind = TermType.OTHER
        g.terms.append(GlossaryTerm(id=_new_id("t"), ko=ko, zh=zh, type=kind, first_chapter=chapter))
        known_terms.add(ko)

    for item in _objects(result.get("addresses")):
        speaker, target = find(item.get("from")), find(item.get("to"))
        ko, zh = _clean(item.get("ko")), _clean(item.get("zh"))
        if not speaker or not target or not ko or not zh or speaker.id == target.id:
            continue
        existing = next(
            (a for a in g.addresses if a.from_id == speaker.id and a.to_id == target.id and a.ko == ko), None
        )
        if existing is None:
            g.addresses.append(GlossaryAddress(id=_new_id("a"), from_id=speaker.id, to_id=target.id, ko=ko, zh=zh))
        elif not existing.locked:
            existing.zh = zh

    minor = result.get("minor") if isinstance(result.get("minor"), dict) else {}
    hit = _clean(minor.get("level")) == "hit"
    g.chapters[chapter] = ChapterCheck(
        extracted_at=datetime.now(UTC),
        minor=MinorFlag.HIT if hit else MinorFlag.NONE,
        minor_who=_clean(minor.get("who")) if hit else "",
        minor_evidence=_clean(minor.get("evidence"))[:300] if hit else "",
    )
    return g


def extract(
    client: ChatClient, glossary: Glossary, regions: list[ReviewRegion], chapter: str, language: str = "ko"
) -> tuple[Glossary, dict]:
    message = build_user_message(glossary, regions, language)
    result, usage = client.chat_json(system(language), message, temperature=0.1, total=300)
    if source_key(language) != "ko":
        result = _rekey(result, source_key(language), "ko")
    return merge(glossary, result, chapter), usage
