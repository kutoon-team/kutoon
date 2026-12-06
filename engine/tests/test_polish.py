from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.glossary.extract import merge
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import ChapterCheck, Glossary, MinorFlag, OcrInfo, RegionKind, RegionOrigin, ReviewRegion
from kutoon_engine.translate.polish import build_items, check_names, needs_polish, parse

from .conftest import TOKEN


def _r(rid: str, kind: RegionKind, text: str | None, **kw) -> ReviewRegion:
    bubble = [0, 0, 100, 100] if kind is RegionKind.BUBBLE else None
    box = None if kind is RegionKind.BUBBLE else [0, 0, 100, 100]
    return ReviewRegion(
        id=rid, kind=kind, origin=RegionOrigin.AUTO, bubble_box=bubble, text_box=box, score=0.9, source_text=text, **kw
    )


GLOSSARY = merge(
    Glossary(),
    {"new_characters": [{"ko": "김미도", "zh": "金美度", "gender": "女", "aliases": [{"ko": "미도", "zh": "美度"}]}]},
    "ch",
)


def test_scope_includes_unreadable_sfx_but_not_human_text() -> None:
    assert needs_polish(_r("a", RegionKind.BUBBLE, "안녕"))
    assert needs_polish(_r("b", RegionKind.TEXT, None, sfx_hint=True)), "unreadable SFX are inferred from context"
    assert needs_polish(_r("c", RegionKind.SFX, None))
    assert not needs_polish(_r("d", RegionKind.BUBBLE, None))
    assert not needs_polish(_r("e", RegionKind.BUBBLE, "안녕", translation="你好", translation_edited=True))


def test_items_carry_lines_for_dialogue_and_ocr_for_sfx() -> None:
    regions = [
        _r("a", RegionKind.BUBBLE, "미도 씨,\n괜찮아?", draft_text="美度小姐，没事吧？"),
        _r("b", RegionKind.TEXT, "저벽", sfx_hint=True),
    ]
    items = build_items(regions, {"a": 7, "b": 8}, reader=None)
    assert items == [
        {"id": "7", "type": "dialogue", "source": "미도 씨,\n괜찮아?", "draft": "美度小姐，没事吧？", "lines": 2},
        {"id": "8", "type": "sfx", "ocr": "저벽"},
    ]


def test_parse_keeps_first_and_ignores_unknown() -> None:
    items = [{"id": "1"}, {"id": "2"}]
    result = {
        "items": [
            {"id": "1", "translation": "甲"},
            {"id": "1", "translation": "重复"},
            "x",
            {"id": "9", "translation": "多余"},
            {"id": "2"},
        ]
    }
    assert parse(result, items) == {"1": {"id": "1", "translation": "甲"}}


def test_check_names_flags_but_never_fixes() -> None:
    r = _r("a", RegionKind.BUBBLE, "미도 씨…", draft_text="美度小姐……")
    assert check_names(r, "小姐……", GLOSSARY) == "润色后没有出现：美度"
    assert check_names(r, "美度小姐……", GLOSSARY) is None


class FakeDeepSeek:
    model = "fake-deepseek"
    host = "fake"

    def __init__(self) -> None:
        self.calls: list[list[dict]] = []

    def chat_json(self, system: str, user: str, **kw):
        items = json.loads(user.rsplit("【本段】\n", 1)[1])["items"]
        self.calls.append(items)
        out = []
        for item in items:
            if item["id"] == "2" and len(self.calls) == 1:
                continue  # forgotten in the first answer -> asked again alone
            if item["type"] == "sfx":
                out.append({"id": item["id"], "translation": "嗒", "ko": "저벅", "certain": item["ocr"] != ""})
            elif "실패" in item["source"]:
                out.append({"id": item["id"], "translation": "还是 실패"})
            else:
                out.append({"id": item["id"], "translation": "润：" + item.get("draft", "直译")})
        return {"items": out}, {}


def _wait(client, auth, job_id: str) -> dict:
    for _ in range(300):
        status = client.get(f"/jobs/{job_id}", headers=auth).json()
        if status["state"] in ("succeeded", "failed"):
            return status
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_polish_job(tmp_path: Path) -> None:
    raw = tmp_path / "作品" / "第01话" / "raw"
    raw.mkdir(parents=True)
    Image.new("RGB", (400, 4000), "white").save(raw / "1.png")
    fake = FakeDeepSeek()
    models = ModelRegistry()
    service = ChapterService(models, deepseek_factory=lambda: fake)
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    auth = {"Authorization": f"Bearer {TOKEN}"}
    path, layout, now = str(raw), service.layout(str(raw)), datetime.now(UTC)
    regions = [
        _r("a", RegionKind.BUBBLE, "미도 씨…", draft_text="美度小姐……"),
        _r("b", RegionKind.BUBBLE, "또", draft_text="又"),
        _r("c", RegionKind.TEXT, "저벽", sfx_hint=True),
        _r("d", RegionKind.TEXT, None, sfx_hint=True),
        _r("e", RegionKind.BUBBLE, "실패", draft_text="失败"),
        _r("f", RegionKind.BUBBLE, "고침", translation="人工译文", translation_edited=True),
    ]
    service.store.update(
        layout,
        lambda d: d.model_copy(
            update={"regions": regions, "reviewed_at": now, "ocr": OcrInfo(engine="x", language="ko", ran_at=now)}
        ),
    )
    service.glossaries.update(
        tmp_path / "作品",
        lambda g: GLOSSARY.model_copy(
            update={"chapters": {"第01话/raw": ChapterCheck(extracted_at=now, minor=MinorFlag.NONE)}}
        ),
    )

    job = client.post("/chapters/polish", json={"path": path}, headers=auth)
    assert job.status_code == 202 and _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    doc = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    by_id = {r["id"]: r for r in doc["regions"]}
    assert by_id["a"]["translation"] == "润：美度小姐……"
    assert by_id["b"]["translation"] == "润：又", "the item missing from the first answer was re-asked"
    assert [len(c) for c in fake.calls] == [5, 1], "only the missing item is asked again"
    assert (by_id["c"]["translation"], by_id["c"]["sfxReading"], by_id["c"]["sfxGuessed"]) == ("嗒", "저벅", False)
    assert by_id["d"]["translation"] == "嗒" and by_id["d"]["sfxGuessed"], "unreadable SFX: inferred, flagged"
    assert by_id["e"]["translation"] is None and "韩文" in by_id["e"]["polishNote"]
    assert by_id["f"]["translation"] == "人工译文"
    assert doc["polish"]["polished"] == 4 and doc["polish"]["failed"] == 1

    edit = {"path": path, "baseRevision": doc["revision"], "ops": [{"op": "update", "id": "d", "translation": "舔"}]}
    after = {r["id"]: r for r in client.post("/chapters/regions/edit", json=edit, headers=auth).json()["regions"]}
    assert after["d"]["translation"] == "舔" and after["d"]["translationEdited"] and not after["d"]["sfxGuessed"]

    # Re-polish one sentence: only it is sent (with the whole chapter as context) and overwritten,
    # even though a person edited it; other edited regions stay as they are.
    edit = {
        "path": path,
        "baseRevision": after_rev(client, auth, path),
        "ops": [{"op": "update", "id": "a", "translation": "手改"}],
    }
    client.post("/chapters/regions/edit", json=edit, headers=auth)
    calls_before = len(fake.calls)
    job = client.post("/chapters/polish", json={"path": path, "regionIds": ["a"]}, headers=auth)
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    assert [len(c) for c in fake.calls[calls_before:]] == [1], "only the selected sentence"
    doc2 = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    by_id2 = {r["id"]: r for r in doc2["regions"]}
    assert by_id2["a"]["translation"] == "润：美度小姐……" and not by_id2["a"]["translationEdited"]
    assert by_id2["d"]["translation"] == "舔" and by_id2["f"]["translation"] == "人工译文"
    assert doc2["polish"] == doc["polish"], "the chapter's polish record is kept"


def after_rev(client, auth, path: str) -> int:
    return client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]["revision"]


class _FakeChat:
    model = "fake"

    def __init__(self, answer: dict) -> None:
        self.answer = answer

    def chat_json(self, system, user, **kw):
        return self.answer, None


def test_moderate_polish_keeps_draft_unless_fixed() -> None:
    """ "keep" uses the draft verbatim (even if the model echoed it differently); "fix" records why."""
    from kutoon_engine.translate.polish import polish_batch

    regions = [
        _r("a", RegionKind.BUBBLE, "안녕", draft_text="你好…"),
        _r("b", RegionKind.BUBBLE, "그만 좀… 빨아", draft_text="够了……快吸啊"),
        _r("c", RegionKind.BUBBLE, "가자", draft_text="走吧"),
    ]
    answer = {
        "items": [
            {"id": "1", "action": "keep", "translation": "你好呀", "meaning": "打招呼"},
            {"id": "2", "action": "fix", "change": "그만 = 别再", "translation": "别再吸了……"},
            {"id": "3", "action": "fix", "translation": "我们走吧"},
        ]
    }
    numbers = {"a": 1, "b": 2, "c": 3}
    out = polish_batch(_FakeChat(answer), regions, numbers, Glossary(), [], None)
    assert out["a"].translation == "你好……" and out["a"].change is None
    assert out["b"].translation == "别再吸了……" and out["b"].change == "그만 = 别再"
    assert out["c"].translation == "我们走吧" and out["c"].change


def test_sfx_the_handwriting_model_could_not_read_are_not_guessed(tmp_path: Path) -> None:
    """After the SFX reader ran, an SFX with no reading and no OCR is likely a misdetection (a lamp):
    it is not sent to DeepSeek (so 去字 will not erase the artwork) and carries a note instead."""
    raw = tmp_path / "作品" / "第01话"
    raw.mkdir(parents=True)
    Image.new("RGB", (400, 4000), "white").save(raw / "1.png")
    fake = FakeDeepSeek()
    models = ModelRegistry()
    service = ChapterService(models, deepseek_factory=lambda: fake)
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    auth = {"Authorization": f"Bearer {TOKEN}"}
    path, layout, now = str(raw), service.layout(str(raw)), datetime.now(UTC)
    regions = [
        _r("c", RegionKind.TEXT, "저벽", sfx_hint=True, sfx_read="저벅"),
        _r("d", RegionKind.TEXT, None, sfx_hint=True),
    ]
    ocr = OcrInfo(engine="x", language="ko", ran_at=now, sfx_reader="ko-hand-ocr-vl")
    service.store.update(layout, lambda d: d.model_copy(update={"regions": regions, "reviewed_at": now, "ocr": ocr}))
    service.glossaries.update(
        tmp_path / "作品",
        lambda g: GLOSSARY.model_copy(
            update={"chapters": {"第01话": ChapterCheck(extracted_at=now, minor=MinorFlag.NONE)}}
        ),
    )
    job = client.post("/chapters/polish", json={"path": path}, headers=auth)
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    by_id = {
        r["id"]: r
        for r in client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]["regions"]
    }
    assert by_id["c"]["translation"] == "嗒" and by_id["c"]["sfxRead"] == "저벅"
    assert by_id["d"]["translation"] is None and "误检" in by_id["d"]["polishNote"]
    assert all(item["id"] != "2" for call in fake.calls for item in call), "never sent to DeepSeek"


def test_polish_sends_the_whole_cast_even_when_nobody_is_named() -> None:
    """Korean often names nobody (오빠, no subject): the work's whole character table, with gender and
    relationship, goes with every batch, in the cached prefix after the chapter (user 2026-11-06)."""
    from kutoon_engine.translate.polish import polish_batch

    glossary = merge(
        GLOSSARY,
        {"new_characters": [{"ko": "이영", "zh": "李英", "gender": "女", "role": "金美度的妹妹"}]},
        "ch",
    )
    seen: list[str] = []

    class Capture(_FakeChat):
        def chat_json(self, system, user, **kw):
            seen.append(user)
            return super().chat_json(system, user, **kw)

    regions = [_r("a", RegionKind.BUBBLE, "언니, 괜찮아?", draft_text="姐姐，没事吧？")]
    answer = {"items": [{"id": "1", "action": "keep", "translation": "姐姐，没事吧？"}]}
    polish_batch(Capture(answer), regions, {"a": 1}, glossary, [], None, chapter="【全话原文】\n[1] 언니")
    message = seen[0]
    cast = message.index("【人物表（整部作品）】")
    assert message.index("【全话原文】") < cast < message.index("【本段】")
    assert "金美度（김미도、미도→美度）：女" in message
    assert "李英（이영）：女，金美度的妹妹" in message
    assert "【术语】" not in message, "nobody is named in this batch: no per-batch name list"


def test_polish_runs_on_the_thinking_model_by_default(monkeypatch) -> None:
    """Plan F (2026-11-06): polish uses deepseek-reasoner unless Settings picks another model;
    thinking models get no temperature and a larger output budget (reasoning counts against it)."""
    from kutoon_engine.llm import polish_client
    from kutoon_engine.translate.polish import call_params

    monkeypatch.setenv("COMIC_DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setenv("COMIC_DEEPSEEK_MODEL", "deepseek-chat")  # glossary extraction keeps its own model
    monkeypatch.delenv("COMIC_POLISH_MODEL", raising=False)
    client = polish_client()
    assert client is not None and client.model == "deepseek-reasoner" and client.first_token >= 300
    assert "temperature" not in call_params(client.model) and call_params(client.model)["max_tokens"] == 32000

    monkeypatch.setenv("COMIC_POLISH_MODEL", "deepseek-chat")
    client = polish_client()
    assert client is not None and client.model == "deepseek-chat"
    assert call_params(client.model) == {"temperature": 0.2, "total": 600, "max_tokens": 8000}

    monkeypatch.delenv("COMIC_DEEPSEEK_API_KEY")
    assert polish_client() is None


def test_polish_reports_items_as_they_stream_in() -> None:
    """A thinking model is silent for ~40 s, then streams its answer: progress follows the answered
    items (one "translation" key each) instead of waiting for the whole batch (user: 润色一直卡住)."""
    from kutoon_engine.translate.polish import polish_batch

    answer = {"items": [{"id": str(i), "action": "keep", "translation": "好"} for i in (1, 2, 3)]}

    class Streaming(_FakeChat):
        def chat_json(self, system, user, *, on_text=None, **kw):
            text = json.dumps(answer, ensure_ascii=False)
            if on_text:
                for cut in range(1, len(text) + 1):
                    on_text(text[:cut])
            return self.answer, None

    regions = [_r(x, RegionKind.BUBBLE, "가", draft_text="好") for x in "abc"]
    seen: list[int] = []
    polish_batch(Streaming(answer), regions, {"a": 1, "b": 2, "c": 3}, Glossary(), [], None, on_items=seen.append)
    assert seen[0] == 0 and seen[-1] == 3
    assert sorted(set(seen)) == [0, 1, 2, 3], "one step per answered item"
