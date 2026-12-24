"""Sound effects read and translated by Gemini looking at the picture (`llm.gemini`)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.llm import LLMUnavailable
from kutoon_engine.llm.gemini import gemini_client, parse
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import ChapterCheck, MinorFlag, OcrInfo, RegionKind, TranslateFrom

from .conftest import TOKEN
from .test_draft import FakeMlx
from .test_polish import GLOSSARY, FakeDeepSeek, _r, _wait

ANSWER = "图1写的是「쿵쾅」，心跳得很厉害。\n韩文：쿵쾅\n含义：心脏怦怦狂跳\n译文：怦怦"


def test_parse_reads_the_last_labelled_lines():
    a = parse("先说明……\n译文：咚\n备选：哐\n韩文：쿵\n含义：门被撞开\n译文：砰！")
    assert (a.reading, a.meaning, a.translation) == ("쿵", "门被撞开", "砰！")
    assert parse("这是画面里的灯。\n韩文：无\n含义：不是文字\n译文：无").translation is None
    assert parse("没有按格式回答").translation is None
    # Formats Gemini really used (1화, 2026-11-07): bold labels, alternatives after the answer.
    a = parse("**韩文**：웅성\n**含义**：嘈杂\n**译文**：嗡嗡（备选：嘈杂、议论）")
    assert (a.reading, a.translation) == ("웅성", "嗡嗡")
    assert parse("**韩文：**하하\n**译文：**哈哈（备选：呵呵）").translation == "哈哈"
    assert parse("韩文： 쿵쾅 (kung-kwang)\n译文： 慌慌 / 慌忙").reading == "쿵쾅"
    assert parse("韩文：无（图中是英文标识）\n译文：无").reading is None


def test_parse_reads_how_the_lettering_runs():
    assert parse("韩文：쾅\n译文：哐\n排列：斜排").direction == "rotated"
    assert parse("韩文：푸득\n译文：扑棱\n**排列**：竖排（每个字正立）").direction == "vertical"
    assert parse("韩文：쿵\n译文：咚\n排列：横排/竖排/斜排").direction == "horizontal"
    assert parse("韩文：쿵\n译文：咚").direction is None


def test_parse_reads_the_closest_art_style():
    assert parse("译文：咚\n字体：marker-thin").style == "marker-thin"
    assert parse("译文：咚\n**字体**：brush（粗重）").style == "brush"
    assert parse("译文：咚\n字体：不确定").style is None


def test_sfx_look_fills_in_how_translated_sfx_are_drawn(tmp_path: Path):
    """Drafted before Gemini reported the look: asked again, translations untouched."""
    gemini = FakeGemini()
    path, client, _deepseek, _mlx = _chapter(tmp_path, gemini)
    before = {r["id"]: r for r in _run(path, client, "draft")["regions"]}
    doc = _run(path, client, "sfx/look")
    by_id = {r["id"]: r for r in doc["regions"]}
    for rid in ("c", "d", "e"):
        assert (by_id[rid]["sfxDirection"], by_id[rid]["sfxStyle"]) == ("rotated", "sign-pen")
        assert by_id[rid]["translation"] == before[rid]["translation"]
    assert by_id["a"]["sfxStyle"] is None, "dialogue is not asked"


def test_gemini_client_from_the_environment(monkeypatch):
    monkeypatch.delenv("COMIC_GEMINI_API_KEY", raising=False)
    assert gemini_client() is None
    monkeypatch.setenv("COMIC_GEMINI_API_KEY", "k")
    monkeypatch.setenv("COMIC_GEMINI_MODEL", "gemini-test")
    client = gemini_client()
    assert client is not None and client.model == "gemini-test" and client.key == "k"


class FakeGemini:
    model = "fake-gemini"

    def __init__(self, failing_width: int | None = None, artwork_width: int | None = None) -> None:
        # Asked in parallel: the fake tells the regions apart by their close-up's width.
        self.sizes: list[tuple[tuple[int, int], tuple[int, int]]] = []
        self.failing_width, self.artwork_width = failing_width, artwork_width

    def sfx(self, close_up, scene, language="ko"):
        self.sizes.append((close_up.size, scene.size))
        if close_up.width == self.failing_width:
            raise LLMUnavailable("quota")
        if close_up.width == self.artwork_width:
            return parse("韩文：无\n含义：这是一盏灯\n译文：无")
        return parse(ANSWER)

    def look(self, close_up, scene, language="ko"):
        self.sizes.append((close_up.size, scene.size))
        return parse("排列：斜排\n字体：sign-pen（最像）")


def _chapter(tmp_path: Path, gemini):
    raw = tmp_path / "作品" / "第01话" / "raw"
    raw.mkdir(parents=True)
    Image.new("RGB", (400, 4000), "white").save(raw / "1.png")
    deepseek, mlx = FakeDeepSeek(), FakeMlx()
    models = ModelRegistry()
    service = ChapterService(
        models,
        deepseek_factory=lambda: deepseek,
        mlx_factory=lambda: mlx,
        gemini_factory=(lambda: gemini) if gemini is not None else None,
    )
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    layout, now = service.layout(str(raw)), datetime.now(UTC)
    picture = {"translate_from": TranslateFrom.PICTURE}  # chosen by a person (by default: the text)
    regions = [
        _r("a", RegionKind.BUBBLE, "미도 씨…"),
        _r("c", RegionKind.SFX, "저벽").model_copy(update=picture),
        _r("d", RegionKind.SFX, None).model_copy(update={"text_box": [0, 200, 200, 300], **picture}),
        _r("e", RegionKind.SFX, "쾅", translation="人工", translation_edited=True).model_copy(update=picture),
    ]
    ocr = OcrInfo(engine="x", language="ko", ran_at=now, sfx_reader="hand")
    service.store.update(layout, lambda d: d.model_copy(update={"regions": regions, "reviewed_at": now, "ocr": ocr}))
    check = {"第01话/raw": ChapterCheck(extracted_at=now, minor=MinorFlag.NONE)}
    service.glossaries.update(tmp_path / "作品", lambda g: GLOSSARY.model_copy(update={"chapters": check}))
    return str(raw), client, deepseek, mlx


def _run(path: str, client, step: str) -> dict:
    auth = {"Authorization": f"Bearer {TOKEN}"}
    job = client.post(f"/chapters/{step}", json={"path": path}, headers=auth)
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    return client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]


def test_draft_sends_sound_effects_to_gemini_and_polish_keeps_them(tmp_path: Path):
    gemini = FakeGemini()
    path, client, deepseek, mlx = _chapter(tmp_path, gemini)
    doc = _run(path, client, "draft")
    by_id = {r["id"]: r for r in doc["regions"]}
    assert by_id["a"]["draftText"] == "中文译文", "dialogue: the local model"
    assert all("저벽" not in p for p in mlx.prompts), "no SFX sent to the local model"
    for rid in ("c", "d"):  # d: neither OCR nor the handwriting model could read it
        r = by_id[rid]
        assert (r["translation"], r["draftText"], r["sfxReading"], r["sfxTranslator"]) == (
            "怦怦",
            "怦怦",
            "쿵쾅",
            "gemini",
        )
        assert r["polishMeaning"] == "心脏怦怦狂跳" and not r["sfxGuessed"]
    assert by_id["e"]["translation"] == "人工", "a person's SFX translation stays"
    close, scene = gemini.sizes[0]
    assert close[0] < scene[0], "a close-up of the letters and the wider scene"
    assert "fake-gemini" in doc["draft"]["model"]

    # Polish: dialogue only; the SFX translations are shown as references and left as they are.
    doc = _run(path, client, "polish")
    by_id = {r["id"]: r for r in doc["regions"]}
    assert all(item["type"] != "sfx" for call in deepseek.calls for item in call), "no SFX polished"
    assert by_id["a"]["translation"] == "润：中文译文"
    assert by_id["c"]["translation"] == "怦怦" and by_id["d"]["translation"] == "怦怦"


def test_polish_sees_the_sfx_translations_as_references():
    from kutoon_engine.translate.polish import chapter_text

    sfx = _r("s", RegionKind.SFX, "쿵", translation="咚", sfx_translator="gemini", polish_meaning="门被撞")
    text = chapter_text([_r("a", RegionKind.BUBBLE, "누구야"), sfx], {"a": 1, "s": 2})
    assert "已译「咚」（门被撞）" in text


def test_sfx_gemini_could_not_answer_are_left_to_polish(tmp_path: Path):
    """A failed call, and "not lettering" (not trusted: it said so of real SFX), leave the SFX to
    polish as before: DeepSeek guesses a readable one; an unreadable one is flagged and erased."""
    path, client, deepseek, _mlx = _chapter(tmp_path, FakeGemini(failing_width=115, artwork_width=230))
    by_id = {r["id"]: r for r in _run(path, client, "draft")["regions"]}
    assert by_id["c"]["sfxTranslator"] is None and by_id["d"]["sfxTranslator"] is None
    by_id = {r["id"]: r for r in _run(path, client, "polish")["regions"]}
    sent = [item["id"] for call in deepseek.calls for item in call if item["type"] == "sfx"]
    assert set(sent) == {"2"}, "the readable SFX (c, number 2) is guessed by DeepSeek as before"
    assert by_id["c"]["translation"] == "嗒"
    assert by_id["d"]["translation"] is None and by_id["d"]["polishNote"], "unreadable: flagged for review"


def test_without_a_local_model_deepseek_translates_the_dialogue_directly(tmp_path: Path, monkeypatch):
    """COMIC_DRAFT_BACKEND=none (no machine for the local model): the draft step only has Gemini
    read the sound effects, and polish gets the dialogue without a draft."""
    monkeypatch.setenv("COMIC_DRAFT_BACKEND", "none")
    gemini = FakeGemini()
    path, client, deepseek, mlx = _chapter(tmp_path, gemini)
    doc = _run(path, client, "draft")
    by_id = {r["id"]: r for r in doc["regions"]}
    assert not mlx.prompts, "the local model is not used"
    assert by_id["a"]["draftText"] is None
    assert by_id["c"]["sfxTranslator"] == "gemini"
    assert "无本地初译" in doc["draft"]["model"]

    doc = _run(path, client, "polish")
    by_id = {r["id"]: r for r in doc["regions"]}
    sent = [item for call in deepseek.calls for item in call if item["type"] != "sfx"]
    assert sent and all("draft" not in item for item in sent), "no empty draft sent"
    assert by_id["a"]["translation"] == "润：直译"


def test_by_default_a_drawn_sfx_is_translated_from_its_text(tmp_path: Path):
    """User's choice (2026-12-23): unless a person picks the picture, polish translates the SFX
    from its source text; Gemini is not asked."""
    gemini = FakeGemini()
    path, client, deepseek, _mlx = _chapter(tmp_path, gemini)
    auth = {"Authorization": f"Bearer {TOKEN}"}
    doc = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    ops = [{"op": "update", "id": "c", "translateFrom": "text"}]
    client.post(
        "/chapters/regions/edit", json={"path": path, "baseRevision": doc["revision"], "ops": ops}, headers=auth
    )
    doc = _run(path, client, "draft")
    by_id = {r["id"]: r for r in doc["regions"]}
    assert by_id["c"]["sfxTranslator"] is None and by_id["d"]["sfxTranslator"] == "gemini"
    _run(path, client, "polish")
    sent = [item["id"] for call in deepseek.calls for item in call if item["type"] == "sfx"]
    assert "2" in sent, "polish translates it (#2) from its text"


def test_one_sfx_can_ask_for_qwen_while_the_others_use_gemini(tmp_path: Path, monkeypatch):
    """Both keys set: an SFX set to 千问 is read by Qwen, one set to the picture uses the settings'
    service (Gemini)."""
    from kutoon_engine.llm import online

    gemini, qwen = FakeGemini(), FakeGemini()
    monkeypatch.setattr(online, "gemini_client", lambda: gemini)
    monkeypatch.setattr(online, "qwen_client", lambda: qwen)
    monkeypatch.delenv(online.SFX_PROVIDER_ENV, raising=False)
    path, client, _deepseek, _mlx = _chapter(tmp_path, None)
    auth = {"Authorization": f"Bearer {TOKEN}"}
    doc = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    ops = [{"op": "update", "id": "c", "translateFrom": "qwen"}]
    client.post(
        "/chapters/regions/edit", json={"path": path, "baseRevision": doc["revision"], "ops": ops}, headers=auth
    )
    by_id = {r["id"]: r for r in _run(path, client, "draft")["regions"]}
    assert by_id["c"]["sfxTranslator"] == "qwen" and by_id["d"]["sfxTranslator"] == "gemini"
    assert len(qwen.sizes) == 1 and len(gemini.sizes) == 1


def test_the_places_an_sfx_is_drawn_are_read_from_the_answer():
    from kutoon_engine.llm.gemini import spots

    answer = parse("韩文：짝짝\n译文：啪啪\n位置：[0,0,500,500]; [500,500,1000,1000] ;[490,490,1000,1000]")
    assert answer.spots == ((0.0, 0.0, 0.5, 0.5), (0.5, 0.5, 1.0, 1.0)), "the same place listed twice counts once"
    assert parse("韩文：쿵\n译文：咚\n位置：一处").spots == ()
    assert spots("位置：[0,0,500,500]") == (), "drawn once: nothing to split"
    assert spots("没有位置这一行") == ()


class SpotsGemini(FakeGemini):
    """Reads the 짝짝 of a clapping crowd drawn twice over the close-up."""

    def sfx(self, close_up, scene, language="ko"):
        self.sizes.append((close_up.size, scene.size))
        return parse("韩文：짝짝\n含义：鼓掌\n译文：啪啪\n位置：[0,0,500,500]; [500,500,1000,1000]")

    def spots(self, close_up, scene, language="ko"):
        return self.sfx(close_up, scene, language)


def test_an_sfx_drawn_in_several_places_becomes_one_region_per_place(tmp_path: Path):
    path, client, _deepseek, _mlx = _chapter(tmp_path, SpotsGemini())
    copies = [r for r in _run(path, client, "draft")["regions"] if r["translation"] == "啪啪"]
    assert len(copies) == 4, "c and d (both read from the picture) split in two each"
    boxes = [r["textBox"] for r in copies]
    # c is (0,0)-(100,100); its close-up adds 15 % around it, clipped to the page: (0,0)-(115,115).
    assert [0.0, 0.0, 57.5, 57.5] in boxes and [57.5, 57.5, 115.0, 115.0] in boxes
    assert all(r["kind"] == "sfx" and r["edited"] and r["sfxTranslator"] == "gemini" for r in copies)
    assert not {"c", "d"} & {r["id"] for r in copies}, "new ids"


def test_the_button_splits_an_sfx_already_translated(tmp_path: Path):
    path, client, _deepseek, _mlx = _chapter(tmp_path, SpotsGemini())
    auth = {"Authorization": f"Bearer {TOKEN}"}
    job = client.post("/chapters/sfx/spots", json={"path": path, "regionIds": ["e"]}, headers=auth)
    assert job.status_code == 202, job.text
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    doc = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    copies = [r for r in doc["regions"] if r["translation"] == "人工"]
    assert len(copies) == 2 and all(r["translationEdited"] for r in copies), "the translation kept as it was"
    refused = client.post("/chapters/sfx/spots", json={"path": path, "regionIds": ["a"]}, headers=auth)
    assert refused.status_code == 409, "dialogue is not an SFX"


class RepeatingQwen(FakeGemini):
    """Qwen reads the SFX and says it is drawn many times, without saying where."""

    def sfx(self, close_up, scene, language="ko"):
        self.sizes.append((close_up.size, scene.size))
        return parse("图1中“짝짝”重复出现多次。\n韩文：짝짝\n含义：鼓掌\n译文：啪啪")


def test_when_qwen_says_it_repeats_gemini_finds_the_places(tmp_path: Path, monkeypatch):
    from kutoon_engine.llm import online

    qwen, gemini = RepeatingQwen(), SpotsGemini()
    monkeypatch.setattr(online, "gemini_client", lambda: gemini)
    monkeypatch.setattr(online, "qwen_client", lambda: qwen)
    monkeypatch.setenv(online.SFX_PROVIDER_ENV, "qwen")
    path, client, _deepseek, _mlx = _chapter(tmp_path, None)
    copies = [r for r in _run(path, client, "draft")["regions"] if r["translation"] == "啪啪"]
    assert len(copies) == 4, "c and d each split at the two places Gemini found"
    assert all(r["sfxTranslator"] == "qwen" for r in copies), "Qwen's translation, Gemini's places"
