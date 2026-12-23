"""Chapter polish with DeepSeek: the draft is rewritten into natural Chinese where needed, SFX inferred.

Plan F (user decision 2026-11-06, replaces the V5 "fix only errors" polish): DeepSeek is an editor.
It understands the chapter first, then keeps a draft only when it is both right and natural, and
otherwise rewrites it as a Chinese reader would say it (stiff, split, literal phrasing counts), then
checks the rewrite against the source in its reasoning. Run on the thinking model by default
(`COMIC_POLISH_MODEL`); "keep" still uses the draft verbatim and "fix" records why.

Lessons from novel_translate: keep strict alignment (here by region id); only re-ask the missing
items; auto-check only names, and only flag them.
"""

from __future__ import annotations

import colorsys
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from kutoon_engine.llm import ChatClient
from kutoon_engine.llm.client import is_reasoning
from kutoon_engine.schemas import Glossary, Glyphs, RegionKind, ReviewRegion, SfxEntry, TranslateFrom
from kutoon_engine.script import language_name, untranslated
from kutoon_engine.strip.reader import StripReader
from kutoon_engine.translate import prompts
from kutoon_engine.translate.draft import glossary_hits

UNREADABLE_SFX_NOTE = "看图没有读出文字，可能是误检（灯、花纹等）：确认是误检就删除；是拟声词就手填原文或译文"
BATCH = 40  # items per DeepSeek call (novel_translate used up to 40 paragraphs)
CARRY = 6  # polished lines of the previous batch shown for continuity

_GENDER_ZH = {"m": "男", "f": "女"}


def is_sfx(region: ReviewRegion) -> bool:
    """A sound effect: only once a person (or the SFX dictionary) made it one; a suggestion
    (`sfx_hint`) is translated as its kind until then."""
    return region.kind is RegionKind.SFX


def is_drawn(region: ReviewRegion) -> bool:
    """Hand-lettered or stylised (read by the handwriting model or online, not the text OCR): as
    OCR found or a person set it; before OCR ran, a sound effect is."""
    return region.glyphs is Glyphs.DRAWN if region.glyphs is not None else region.kind is RegionKind.SFX


def from_picture(region: ReviewRegion) -> bool:
    """A drawn sound effect Gemini / Qwen translate from the picture: only when a person chose it
    (by default its source text is translated, user's choice 2026-12-23), or one translated so
    before that choice existed."""
    if not (is_sfx(region) and is_drawn(region)):
        return False
    if region.translate_from is None:
        return bool(region.sfx_translator)
    return region.translate_from is not TranslateFrom.TEXT


def needs_polish(region: ReviewRegion) -> bool:
    if region.translation_edited:
        return False
    if is_sfx(region) and region.sfx_translator and from_picture(region):
        return False  # translated at draft time from the picture (Gemini): polish only reads it
    if is_sfx(region):
        return True  # even unreadable: DeepSeek infers from context (user decision 2026-11-05)
    return bool((region.source_text or "").strip())


def look(reader: StripReader, region: ReviewRegion) -> str:
    """Cheap visual cue for SFX: dominant ink colour and size ("红色，大号")."""
    box = region.text_box or region.bubble_box
    if box is None:
        return ""
    x0, y0, x1, y1 = (int(v) for v in box)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return ""
    px = np.asarray(reader.crop(y0, y1).crop((x0, 0, x1, y1 - y0)).convert("RGB"), dtype=np.float32).reshape(-1, 3)
    px /= 255.0
    mx, mn = px.max(1), px.min(1)
    saturated = px[(mx - mn) / np.maximum(mx, 1e-6) > 0.45]
    if len(saturated) > 0.04 * len(px):
        hue = colorsys.rgb_to_hsv(*np.median(saturated, 0))[0] * 360
        colour = (
            "红色"
            if hue < 20 or hue > 330
            else "橙色"
            if hue < 45
            else "黄色"
            if hue < 70
            else "绿色"
            if hue < 170
            else "蓝色"
            if hue < 260
            else "紫色"
        )
    else:
        colour = "黑白"
    height = y1 - y0
    size = "大号" if height > 220 else "中号" if height > 110 else "小号"
    return f"{colour}，{size}"


def _type(region: ReviewRegion) -> str:
    if is_sfx(region):
        return "sfx"
    return "dialogue" if region.kind is RegionKind.BUBBLE else "text"


def build_items(
    regions: list[ReviewRegion],
    numbers: dict[str, int],
    reader: StripReader | None,
    sfx_lookup: Callable[[str], list[SfxEntry]] | None = None,
) -> list[dict]:
    items = []
    for r in regions:
        item: dict = {"id": str(numbers[r.id]), "type": _type(r)}
        if item["type"] == "sfx":
            item["ocr"] = (r.source_text or "").replace("\n", " ")
            if r.sfx_read:
                item["read"] = r.sfx_read
            if r.text_edited and item["ocr"]:
                item["confirmed"] = True  # a person typed or corrected it: that is the word
            if r.draft_text:
                item["draft"] = r.draft_text
            known = sfx_lookup(r.sfx_reading or r.sfx_read or "") if sfx_lookup else []
            if known:
                item["dict"] = " / ".join(e.zh + (f"（{e.meaning}）" if e.meaning else "") for e in known[:4])
            if reader is not None:
                item["look"] = look(reader, r)
        else:
            item["source"] = r.source_text or ""
            if (r.draft_text or "").strip():
                item["draft"] = r.draft_text  # none: no local draft, DeepSeek translates directly
            item["lines"] = max(1, (r.source_text or "").count("\n") + 1)
        items.append(item)
    return items


def glossary_block(glossary: Glossary, regions: list[ReviewRegion]) -> str:
    """Names, terms and forms of address whose Korean occurs in this batch: the forms to write."""
    text = "\n".join(r.source_text or "" for r in regions)
    lines = [f"{ko} → {zh}" for ko, zh, _ in glossary_hits(glossary, text).terms]
    return "【术语】\n" + "\n".join(lines) if lines else ""


def cast_block(glossary: Glossary) -> str:
    """The work's whole character table, sent with every batch.

    Korean dialogue often names nobody (오빠, 언니, or no subject at all), so a character's gender
    and relationship ("妹妹") must reach DeepSeek even when the batch never names them (user
    decision 2026-11-06). It is the same for every batch, so it sits in the cached prefix.
    """
    lines = []
    for c in glossary.characters:
        names = "、".join([c.ko] + [f"{a.ko}→{a.zh}" for a in c.aliases])
        info = "，".join(x for x in (_GENDER_ZH.get(c.gender.value, ""), c.role) if x)
        lines.append(f"{c.zh}（{names}）" + (f"：{info}" if info else ""))
    return "【人物表（整部作品）】\n" + "\n".join(lines) if lines else ""


def chapter_text(regions: list[ReviewRegion], numbers: dict[str, int]) -> str:
    """The whole chapter's source in reading order: polish reads it for context (who says what to whom).
    Sound effects Gemini already translated show their translation, as a reference.

    Evaluated 2026-11-05: giving the full source beat a separate "understanding notes" pass, whose
    mistakes the polish then followed (e.g. reversed subjects).
    """
    lines = []
    for r in regions:
        kind = "拟声" if is_sfx(r) else ("对白" if r.kind is RegionKind.BUBBLE else "文字")
        line = f"[{numbers[r.id]}]（{kind}）" + ((r.source_text or "").replace("\n", " ") or "（识别不出）")
        if is_sfx(r) and r.sfx_translator and r.translation:
            # Read from the picture at draft time: a reference for the scene, not to be changed.
            line += f" → 已译「{r.translation.replace(chr(10), ' ')}」" + (
                f"（{r.polish_meaning}）" if r.polish_meaning else ""
            )
        lines.append(line)
    return "【全话原文】\n" + "\n".join(lines)


def build_user_message(
    items: list[dict], glossary_text: str, previous: list[str], chapter: str = "", cast: str = ""
) -> str:
    # The chapter and the cast come first: system prompt + chapter + cast is then a prefix shared
    # by every batch, which DeepSeek's context cache serves faster and cheaper.
    parts = []
    if chapter:
        parts.append(chapter)
    if cast:
        parts.append(cast)
    if glossary_text:
        parts.append(glossary_text)
    if previous:
        parts.append("【上文译文（仅供衔接，不要输出）】\n" + "\n".join(previous))
    parts.append("【本段】\n" + json.dumps({"items": items}, ensure_ascii=False))
    return "\n\n".join(parts)


@dataclass
class Polished:
    translation: str | None
    sfx_reading: str | None = None
    sfx_guessed: bool = False
    note: str | None = None
    meaning: str | None = None
    change: str | None = None  # why the draft was changed; None = draft kept


def _clean(text: object) -> str:
    text = str(text or "").replace("\\n", "\n").strip()
    text = re.sub(r"\.{3,}|…{1,}", "……", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def parse(result: dict, items: list[dict]) -> dict[str, dict]:
    """Valid answers by id; duplicates keep the first, unknown ids are ignored."""
    wanted = {i["id"] for i in items}
    out: dict[str, dict] = {}
    for entry in result.get("items") if isinstance(result.get("items"), list) else []:
        if not isinstance(entry, dict):
            continue
        rid = str(entry.get("id", "")).strip()
        if rid in wanted and rid not in out and "translation" in entry:
            out[rid] = entry
    return out


def check_names(region: ReviewRegion, translation: str, glossary: Glossary) -> str | None:
    """Flag (never fix) a glossary name present in the source whose Chinese form vanished."""
    hits = glossary_hits(glossary, region.source_text or "")
    missing = [zh for ko, zh, _ in hits.terms if ko in (region.source_text or "") and zh not in translation]
    if missing and any(zh in (region.draft_text or "") for zh in missing):
        return "润色后没有出现：" + "、".join(dict.fromkeys(missing))
    return None


def polish_batch(
    client: ChatClient,
    regions: list[ReviewRegion],
    numbers: dict[str, int],
    glossary: Glossary,
    previous: list[str],
    reader: StripReader | None,
    chapter: str = "",
    sfx_lookup: Callable[[str], list[SfxEntry]] | None = None,
    on_items: Callable[[int], None] | None = None,
    language: str = "ko",
) -> dict[str, Polished]:
    """`on_items(n)` reports how many items of this batch have been answered so far (streamed)."""
    items = build_items(regions, numbers, reader, sfx_lookup)
    by_number = {str(numbers[r.id]): r for r in regions}
    answers: dict[str, dict] = {}
    pending = items
    cast = cast_block(glossary)
    for _attempt in range(2):  # second round asks only for what is missing
        glossary_text = glossary_block(glossary, [by_number[i["id"]] for i in pending])
        message = build_user_message(pending, glossary_text, previous, chapter, cast)
        progress = None
        if on_items is not None:
            already = len(answers)

            def progress(text: str, already: int = already) -> None:
                # Each answered item carries one "translation" key; the thinking phase emits none.
                on_items(min(len(items), already + text.count('"translation"')))

        result, _usage = client.chat_json(
            prompts.polish_system(language), message, on_text=progress, **call_params(client.model)
        )
        answers.update(parse(result, pending))
        if on_items is not None:
            on_items(len(answers))
        pending = [i for i in items if i["id"] not in answers]
        if not pending:
            break

    out: dict[str, Polished] = {}
    for number, region in by_number.items():
        entry = answers.get(number)
        if entry is None:
            out[region.id] = Polished(translation=None, note="润色没有返回这一项")
            continue
        text = _clean(entry.get("translation"))
        meaning = _clean(entry.get("meaning")) or None
        if untranslated(language, text):
            out[region.id] = Polished(translation=None, note=f"润色结果仍含{language_name(language)}")
            continue
        if is_sfx(region):
            out[region.id] = Polished(
                translation=text or None,
                sfx_reading=_clean(entry.get(prompts.source_key(language))) or None,
                sfx_guessed=entry.get("certain") is not True,
                note=None if text else "润色没有给出拟声词",
                meaning=meaning,
            )
        else:
            draft = _clean(region.draft_text)
            change = _clean(entry.get("change")) or None
            if draft and (str(entry.get("action", "")).strip().lower() == "keep" or text == draft):
                text, change = draft, None  # kept: the draft verbatim, whatever the model echoed
            elif draft and not change:
                change = "已修改（未说明原因）"
            out[region.id] = Polished(
                translation=text or None, note=check_names(region, text, glossary), meaning=meaning, change=change
            )
    return out


def call_params(model: str) -> dict:
    """Thinking models ignore temperature and spend output tokens on reasoning (8000 was too few)."""
    if is_reasoning(model):
        return {"total": 1500, "max_tokens": 32000}
    return {"temperature": 0.2, "total": 600, "max_tokens": 8000}


def batch_plan(model: str) -> tuple[int, int]:
    """(items per call, calls in parallel). A thinking model reasons ~40 s before its first word, so
    smaller batches with more in parallel finish sooner and show progress earlier."""
    return (12, 8) if is_reasoning(model) else (25, 4)


def batches(regions: list[ReviewRegion], size: int = BATCH) -> list[list[ReviewRegion]]:
    return [regions[i : i + size] for i in range(0, len(regions), size)]
