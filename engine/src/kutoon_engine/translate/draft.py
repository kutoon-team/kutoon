"""Per-region drafts with the local Hy-MT2 model served by omlx (shared with novel_translate)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from kutoon_engine.llm import ChatClient, LLMUnavailable
from kutoon_engine.schemas import Gender, Glossary, GlossaryCharacter, RegionKind, ReviewRegion
from kutoon_engine.translate import prompts

MLX_HOST_ENV = "COMIC_MLX_HOST"
MLX_MODEL_ENV = "COMIC_MLX_MODEL"
MLX_KEY_ENV = "COMIC_MLX_API_KEY"
DEFAULT_MLX_HOST = "127.0.0.1:8999"
DEFAULT_MLX_MODEL = "Hy-MT2-7B-8bit"

#: Official Hy-MT2 sampling (design.md §④); short bubbles need few tokens.
SAMPLING = {"temperature": 0.7, "top_p": 0.6, "top_k": 20, "repetition_penalty": 1.05}
CONTEXT_REGIONS = 3
MIN_ALIAS_LEN = 2  # a one-syllable alias would match inside unrelated words

_HANGUL = re.compile(r"[가-힣]")
_PREFIX = re.compile(r"^\s*(?:译文|翻译|译|中文|Translation)\s*[:：]\s*")
_SAME_CHAR_RUN = re.compile(r"(.)\1{19,}")
_GENDER_ZH = {Gender.MALE: "男", Gender.FEMALE: "女"}
_KIND_LABEL = {RegionKind.BUBBLE: "对白", RegionKind.TEXT: "文字", RegionKind.SFX: "拟声"}


#: "local" (default): the local model drafts the dialogue before DeepSeek polishes it. "none": no
#: local model (a machine without the memory for it): DeepSeek translates the dialogue directly at
#: polish time; Gemini still reads the sound effects at draft time (user's choice, 2026-12-06).
DRAFT_BACKEND_ENV = "COMIC_DRAFT_BACKEND"


def local_draft_enabled() -> bool:
    return os.environ.get(DRAFT_BACKEND_ENV, "local").strip().lower() != "none"


def mlx_client() -> ChatClient:
    host = os.environ.get(MLX_HOST_ENV, DEFAULT_MLX_HOST).strip()
    if "://" not in host:
        host = "http://" + host
    if host.rstrip("/").endswith(":") or host.count(":") < 2:  # bare IP: default omlx port
        host = host.rstrip("/") + ":8999"
    return ChatClient(
        base=host.rstrip("/") + "/v1",
        model=os.environ.get(MLX_MODEL_ENV, DEFAULT_MLX_MODEL),
        key=os.environ.get(MLX_KEY_ENV) or None,
        first_token=120.0,  # the first call may have to load the 8 GB model
    )


@dataclass(frozen=True)
class Hits:
    terms: list[tuple[str, str, bool]]  # (ko, zh, name_is_common_word)
    people: list[GlossaryCharacter]


def glossary_hits(glossary: Glossary, text: str) -> Hits:
    """Entries whose Korean form occurs in `text`, longest first so 김미도 wins over 미도."""
    terms: dict[str, tuple[str, bool]] = {}
    people: list[GlossaryCharacter] = []
    for c in glossary.characters:
        forms = [(c.ko, c.zh)] + [(a.ko, a.zh) for a in c.aliases]
        hit = False
        for ko, zh in forms:
            if len(ko) >= MIN_ALIAS_LEN and ko in text:
                terms.setdefault(ko, (zh, False))
                hit = True
        if hit:
            people.append(c)
    for t in glossary.terms:
        if len(t.ko) >= MIN_ALIAS_LEN and t.ko in text:
            terms.setdefault(t.ko, (t.zh, False))
    for a in glossary.addresses:
        if len(a.ko) >= MIN_ALIAS_LEN and a.ko in text:
            terms.setdefault(a.ko, (a.zh, False))
    ordered = sorted(terms.items(), key=lambda kv: -len(kv[0]))
    return Hits(terms=[(ko, zh, common) for ko, (zh, common) in ordered], people=people)


def build_prompt(region: ReviewRegion, previous: list[ReviewRegion], glossary: Glossary) -> str:
    text = (region.source_text or "").strip()
    hits = glossary_hits(glossary, text + "\n" + "\n".join(p.source_text or "" for p in previous))
    parts: list[str] = []
    own = [t for t in hits.terms if t[0] in text]
    if own:
        lines = [
            (prompts.TERM_LINE_COMMON_WORD if common else prompts.TERM_LINE).format(ko=ko, zh=zh)
            for ko, zh, common in own
        ]
        parts.append(prompts.TERMS_HEADER + "\n" + "\n".join(lines))

    context: list[str] = []
    for c in hits.people:
        info = "，".join(x for x in (_GENDER_ZH.get(c.gender, ""), c.role) if x)
        context.append(f"人物：{c.ko}（{c.zh}）" + (f"：{info}" if info else ""))
    for p in previous:
        if p.source_text:
            context.append(f"前文（{_KIND_LABEL[p.kind]}）：" + p.source_text.replace("\n", " "))
    if context:
        parts.append(prompts.CONTEXT.format(context="\n".join(context)))
        parts.append(prompts.INSTRUCTION_WITH_CONTEXT.format(style=prompts.STYLE, text=text))
    else:
        parts.append(prompts.INSTRUCTION.format(style=prompts.STYLE, text=text))
    return "\n\n".join(parts)


def clean_output(text: str) -> str:
    text = _PREFIX.sub("", text.strip())
    pairs = {'"': '"', "'": "'", "“": "”", "「": "」", "『": "』"}
    if len(text) >= 2 and pairs.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def problem(draft: str) -> str | None:
    """Why a draft must be retried, or None if it is acceptable."""
    if not draft:
        return "empty"
    if _HANGUL.search(draft):
        return "untranslated Korean"
    if _SAME_CHAR_RUN.search(draft):
        return "repetition"
    pieces = [p for p in re.split(r"[\s，。！？…,.!?]+", draft) if len(p) >= 2]
    if pieces and max(pieces.count(p) for p in set(pieces)) >= 4:
        return "repetition"
    return None


@dataclass(frozen=True)
class DraftResult:
    text: str | None
    attempts: int
    error: str | None = None


def draft_region(
    client: ChatClient, region: ReviewRegion, previous: list[ReviewRegion], glossary: Glossary, retries: int = 3
) -> DraftResult:
    prompt = build_prompt(region, previous, glossary)
    lines = max(1, (region.source_text or "").count("\n") + 1)
    reason = None
    for attempt in range(1, retries + 1):
        try:
            raw, _usage = client.chat(
                [{"role": "user", "content": prompt}],
                max_tokens=min(1024, 96 * lines + 64),
                total=120,
                **SAMPLING,
            )
        except LLMUnavailable as exc:
            reason = str(exc)
            continue
        draft = clean_output(raw)
        reason = problem(draft)
        if reason is None:
            return DraftResult(text=draft, attempts=attempt)
    return DraftResult(text=None, attempts=retries, error=reason)
