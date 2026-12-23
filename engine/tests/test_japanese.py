"""Japanese manga through the AI steps: text helpers, the SFX dictionary, prompts, and the OCR job
(manga-ocr for bubbles, Gemini / Qwen for what it cannot read)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from kutoon_engine.glossary import extract as gx
from kutoon_engine.glossary.prompts import system as glossary_system
from kutoon_engine.llm.online import OnlineReader
from kutoon_engine.ocr import clean_lines
from kutoon_engine.ocr.manga import clean as manga_clean
from kutoon_engine.ocr.sfx import sfx_hint_reason
from kutoon_engine.review import service as svc
from kutoon_engine.review.service import ChapterService, looks_like_sentence
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import Glossary, RegionKind, RegionOrigin, ReviewRegion
from kutoon_engine.script import letter_count, untranslated
from kutoon_engine.sfx.dictionary import SfxDictionaryStore, key
from kutoon_engine.translate import prompts
from kutoon_engine.translate.draft import problem


def test_what_counts_as_japanese_and_as_left_untranslated() -> None:
    assert letter_count("ja", "保明くん!") == 4 and letter_count("ko", "보명 씨") == 3
    assert untranslated("ja", "你好です") and not untranslated("ja", "保明，你来了")  # kanji are Chinese too
    assert problem("我知道了ね", "ja") == "untranslated Japanese" and problem("我知道了", "ja") is None
    assert sfx_hint_reason(RegionKind.TEXT, "ごろん", "ja") == "short"
    assert sfx_hint_reason(RegionKind.TEXT, "死ね二度と連絡してくるな", "ja") is None
    text, _ = clean_lines(OnlineReader.recognize(_Reader("昨日の\n保明くんの"), None))
    assert text == "昨日の\n保明くんの", "Japanese lines are kept, in order"
    assert manga_clean("お目覚め ですか...") == "お目覚めですか……"


def test_sentences_and_sound_effects_in_handwriting() -> None:
    assert looks_like_sentence("死ね二度と連絡してくるな", "ja")
    assert not looks_like_sentence("ふしゅるるる…", "ja") and not looks_like_sentence("ドドドドド", "ja")
    assert not looks_like_sentence("ごろん", "ja")


def test_sfx_dictionary_matches_kana_spellings(tmp_path: Path) -> None:
    assert key("ja", "どきどき") == key("ja", "ドキドキ") and key("ja", "ドンッ") == key("ja", "ドン")
    store = SfxDictionaryStore(tmp_path)
    lookup = store.lookup("ja")
    assert lookup("ザワ") and lookup("どきどき") and lookup("ドキドキ…")
    assert store.snap("ja", "ザア") == "ザア", "spelling is only corrected on Hangul"


def test_japanese_prompts_keep_the_safety_check_and_name_the_language() -> None:
    assert "日文" in prompts.polish_system("ja") and '"ja"' in prompts.polish_system("ja")
    assert "韩" not in prompts.polish_system("ja") and "日本漫画" in prompts.style("ja")
    ja = glossary_system("ja")
    assert "minor" in ja and "高校生" in ja and "未满18岁" in ja and "韩" not in ja


class _Chat:
    def __init__(self, answer: dict) -> None:
        self.answer, self.system, self.message = answer, "", ""

    def chat_json(self, system, message, **_kw):
        self.system, self.message = system, message
        return self.answer, {}


def test_glossary_speaks_japanese_to_the_model_and_stores_spellings_as_before() -> None:
    region = ReviewRegion(
        id="a", kind=RegionKind.BUBBLE, origin=RegionOrigin.AUTO, bubble_box=[0, 0, 9, 9], text_box=None,
        score=0.9, source_text="保明くん",
    )  # fmt: skip
    chat = _Chat(
        {
            "new_characters": [{"ja": "保明", "zh": "保明", "gender": "男", "role": "主角", "aliases": []}],
            "minor": {"level": "none"},
        }
    )
    merged, _ = gx.extract(chat, Glossary(), [region], "第4话", "ja")
    assert chat.system == glossary_system("ja") and "保明くん" in chat.message
    assert [(c.ko, c.zh) for c in merged.characters] == [("保明", "保明")]


class _Reader:
    """Stands for an OnlineReader in `recognize` (only `read` is used)."""

    CONFIDENCE = 0.9

    def __init__(self, text: str) -> None:
        self.text = text

    def read(self, _image) -> str:
        return self.text


class _Online:
    """Gemini reading crops: told apart by the crop's width."""

    can_see = True
    vision_name = "gemini"

    def __init__(self, answers: dict[int, str]) -> None:
        self.answers = answers

    def read_crop(self, image, language="ko") -> str:
        assert language == "ja"
        return next((t for w, t in self.answers.items() if abs(image.width - w) <= 40), "")


def test_ocr_reads_a_japanese_chapter_online_without_manga_ocr(tmp_path: Path, monkeypatch) -> None:
    chapter = tmp_path / "笑面夜叉" / "第4话"
    chapter.mkdir(parents=True)
    Image.new("RGB", (800, 1200), "white").save(chapter / "1.png")
    service = ChapterService(ModelRegistry())
    state = service.work_state(str(chapter))
    service.save_work(str(chapter), state.settings.revision, "ja", "zh-Hans", "ai")

    def region(rid, kind, box):
        bubble = box if kind is RegionKind.BUBBLE else None
        return ReviewRegion(
            id=rid, kind=kind, origin=RegionOrigin.AUTO, bubble_box=bubble,
            text_box=None if kind is RegionKind.BUBBLE else box, score=0.9,
        )  # fmt: skip

    regions = [
        region("bubble", RegionKind.BUBBLE, [500, 50, 700, 450]),  # crop ~150 wide (inset)
        region("aside", RegionKind.TEXT, [100, 600, 400, 700]),  # ~300 (+ margins)
        region("sfx", RegionKind.SFX, [100, 900, 700, 1100]),  # ~600
    ]
    layout = service.layout(str(chapter))
    service.store.update(layout, lambda d: d.model_copy(update={"regions": regions, "reviewed_at": datetime.now(UTC)}))
    online = _Online({160: "保明くん\nプレゼントです", 330: "ゴ\nロ\nン", 640: "ザ\nワ"})
    monkeypatch.setattr(svc, "online_client", lambda: online)
    monkeypatch.setattr(ChapterService, "_manga_ocr_installed", lambda self: False)

    job = service.start_ocr(str(chapter))
    for _ in range(100):
        status = service.jobs.get(job.id)
        if status.state in ("succeeded", "failed"):
            break
        time.sleep(0.05)
    assert status.state == "succeeded", status.error
    doc = service.store.load(layout)
    by_id = {r.id: r for r in doc.regions}
    assert by_id["bubble"].source_text == "保明くん\nプレゼントです"
    # Read as one word (a vertical SFX), found in the dictionary: made a sound effect.
    assert (by_id["aside"].source_text, by_id["aside"].kind) == ("ゴロン", RegionKind.SFX)
    assert by_id["sfx"].sfx_read == "ザワ"
    assert doc.ocr.engine == "gemini" and doc.ocr.language == "ja"
    assert doc.regions[0].id == "bubble", "right to left: the bubble on the right comes first"


def test_ocr_asks_for_a_reader_when_japanese_has_none(tmp_path: Path, monkeypatch) -> None:
    chapter = tmp_path / "作品" / "第1话"
    chapter.mkdir(parents=True)
    Image.new("RGB", (100, 100), "white").save(chapter / "1.png")
    service = ChapterService(ModelRegistry())
    state = service.work_state(str(chapter))
    service.save_work(str(chapter), state.settings.revision, "ja", "zh-Hans", "ai")
    layout = service.layout(str(chapter))
    service.store.update(layout, lambda d: d.model_copy(update={"reviewed_at": datetime.now(UTC)}))
    monkeypatch.setattr(svc, "online_client", lambda: None)
    monkeypatch.setattr(ChapterService, "_manga_ocr_installed", lambda self: False)
    try:
        service.start_ocr(str(chapter))
    except svc.JobFailure as exc:
        assert "manga-ocr" in exc.message
    else:
        raise AssertionError("no reader: the job must not start")


def test_a_column_read_one_character_per_line_is_joined() -> None:
    from kutoon_engine.llm.online import join_stacked

    assert join_stacked("お\n目\n覚\nめ\nで\nす\nか") == "お目覚めですか"
    assert join_stacked("昨日の保明くんの\n親孝行ぶりには") == "昨日の保明くんの\n親孝行ぶりには", "columns stay"
    assert join_stacked("イヤ\nこっちだ") == "イヤ\nこっちだ"
