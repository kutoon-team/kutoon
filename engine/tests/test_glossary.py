from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.glossary import chapter_key, series_root
from kutoon_engine.glossary.edits import GlossaryEditError, apply_glossary_ops
from kutoon_engine.glossary.extract import chapter_lines, merge
from kutoon_engine.llm import ChatClient, LLMRejected, LLMUnavailable
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import (
    Gender,
    Glossary,
    GlossaryCharacter,
    GlossaryDelete,
    GlossaryEntryKind,
    GlossaryUpsert,
    MinorFlag,
    RegionKind,
    RegionOrigin,
    ReviewRegion,
)

from .conftest import TOKEN

# -- paths ---------------------------------------------------------------------------


def test_series_root_and_chapter_key(tmp_path: Path) -> None:
    raw = tmp_path / "作品" / "第01话" / "raw"
    raw.mkdir(parents=True)
    flat = tmp_path / "作品" / "第02话"
    flat.mkdir()
    assert series_root(raw) == (tmp_path / "作品").resolve()
    assert chapter_key(raw) == "第01话", "the version folder is not part of the key"
    assert series_root(flat) == (tmp_path / "作品").resolve() and chapter_key(flat) == "第02话"


# -- extraction input & merge -----------------------------------------------------------


def _r(n: int, kind: RegionKind, text: str | None, hint: bool = False) -> ReviewRegion:
    return ReviewRegion(
        id=f"r{n}",
        kind=kind,
        origin=RegionOrigin.AUTO,
        bubble_box=[0, 0, 10, 10] if kind is RegionKind.BUBBLE else None,
        text_box=None if kind is RegionKind.BUBBLE else [0, 0, 10, 10],
        score=0.9,
        source_text=text,
        sfx_hint=hint,
    )


def test_chapter_lines_keep_numbers_and_skip_sfx_noise() -> None:
    regions = [
        _r(1, RegionKind.BUBBLE, "미도 씨,\n괜찮아?"),
        _r(2, RegionKind.TEXT, "이건율", hint=True),  # a suggested SFX may be a name (a caller's)
        _r(3, RegionKind.SFX, "저벅"),
        _r(4, RegionKind.TEXT, "원작 김살구"),
        _r(5, RegionKind.BUBBLE, "YoloK"),  # no Hangul
    ]
    assert chapter_lines(regions) == ["[1]（对白）미도 씨, 괜찮아?", "[2]（文字）이건율", "[4]（文字）원작 김살구"]


def test_merge_adds_new_and_never_touches_locked() -> None:
    known = Glossary(
        characters=[
            GlossaryCharacter(id="c-mido", ko="김미도", zh="金美度", gender=Gender.UNKNOWN),
            GlossaryCharacter(id="c-boss", ko="사장", zh="老板", gender=Gender.UNKNOWN, locked=True),
        ]
    )
    result = {
        "new_characters": [
            {
                "ko": "이영",
                "zh": "李英",
                "gender": "女",
                "role": "美度的妹妹",
                "aliases": [{"ko": "영이", "zh": "英英"}],
            },
            {"ko": "김미도", "zh": "金美都"},  # already known: ignored
            {"ko": "", "zh": "无名"},
        ],
        "gender_updates": [{"ko": "김미도", "gender": "女"}, {"ko": "사장", "gender": "男"}],
        "alias_updates": [{"ko": "김미도", "aliases": [{"ko": "미도", "zh": "美度"}]}],
        "new_terms": [{"ko": "수원반점", "zh": "水原饭店", "type": "place"}, {"ko": "x", "zh": "y", "type": "weird"}],
        "addresses": [
            {"from": "이영", "to": "김미도", "ko": "언니", "zh": "姐姐"},
            {"from": "미도", "to": "사장", "ko": "사장님", "zh": "老板"},  # alias resolves to 김미도
            {"from": "모르는사람", "to": "김미도", "ko": "야", "zh": "喂"},  # unknown speaker: dropped
        ],
        "minor": {"level": "none"},
    }
    g = merge(known, result, "第01话/raw")
    by_ko = {c.ko: c for c in g.characters}
    assert by_ko["김미도"].gender is Gender.FEMALE and by_ko["김미도"].zh == "金美度"
    assert by_ko["김미도"].aliases[0].ko == "미도"
    assert by_ko["사장"].gender is Gender.UNKNOWN, "locked entries are never changed by extraction"
    assert by_ko["이영"].first_chapter == "第01话/raw" and by_ko["이영"].gender is Gender.FEMALE
    assert [(t.ko, t.type.value) for t in g.terms] == [("수원반점", "place"), ("x", "other")]
    assert {(a.ko, a.zh) for a in g.addresses} == {("언니", "姐姐"), ("사장님", "老板")}
    assert g.chapters["第01话/raw"].minor is MinorFlag.NONE


def test_merge_survives_malformed_items_and_rejects_generic_aliases() -> None:
    result = {
        "new_characters": [
            "王五",
            {
                "ko": "김미도",
                "zh": "金美度",
                "aliases": ["x", {"ko": "오빠", "zh": "哥哥"}, {"ko": "미도", "zh": "美度"}],
            },
        ],
        "alias_updates": "oops",
        "addresses": [None, 3],
        "minor": "none",
    }
    g = merge(Glossary(), result, "ch1")
    assert [(c.ko, [a.ko for a in c.aliases]) for c in g.characters] == [("김미도", ["미도"])]
    assert g.chapters["ch1"].minor is MinorFlag.NONE


def test_merge_records_minor_hit() -> None:
    g = merge(Glossary(), {"minor": {"level": "hit", "who": "A", "evidence": "고등학생이었던…"}}, "ch1")
    check = g.chapters["ch1"]
    assert check.minor is MinorFlag.HIT and check.minor_evidence == "고등학생이었던…"


# -- human edits ---------------------------------------------------------------------------


def test_upsert_locks_and_delete_cascades_addresses() -> None:
    g = merge(
        Glossary(),
        {
            "new_characters": [{"ko": "A", "zh": "甲"}, {"ko": "B", "zh": "乙"}],
            "addresses": [{"from": "A", "to": "B", "ko": "오빠", "zh": "哥哥"}],
        },
        "ch1",
    )
    a = next(c for c in g.characters if c.ko == "A")
    g2 = apply_glossary_ops(
        g, [GlossaryUpsert(kind=GlossaryEntryKind.CHARACTER, character=a.model_copy(update={"zh": "阿甲"}))]
    )
    edited = next(c for c in g2.characters if c.id == a.id)
    assert edited.zh == "阿甲" and edited.locked
    g3 = apply_glossary_ops(g2, [GlossaryDelete(kind=GlossaryEntryKind.CHARACTER, id=a.id)])
    assert [c.ko for c in g3.characters] == ["B"] and g3.addresses == []
    with pytest.raises(GlossaryEditError):
        apply_glossary_ops(g3, [GlossaryDelete(kind=GlossaryEntryKind.TERM, id="nope")])


# -- streaming client ----------------------------------------------------------------------


class _FakeSSE(BaseHTTPRequestHandler):
    script: ClassVar[list[str]] = []
    status = 200
    delay = 0.0

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.status != 200:
            self.send_response(self.status)
            self.end_headers()
            self.wfile.write(b'{"error":"nope"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for line in self.script:
            self.wfile.write((line + "\n\n").encode())
            self.wfile.flush()
            time.sleep(self.delay)

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def fake_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeSSE)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


def _client(server, **kw) -> ChatClient:
    return ChatClient(base=f"http://127.0.0.1:{server.server_port}", model="m", key="k", **kw)


def _delta(text: str) -> str:
    return "data: " + json.dumps({"choices": [{"delta": {"content": text}}]})


def test_stream_ignores_keepalive_and_joins_content(fake_server) -> None:
    _FakeSSE.status, _FakeSSE.delay = 200, 0.0
    _FakeSSE.script = [
        ": keep-alive",
        _delta('{"a":'),
        _delta(" 1}"),
        'data: {"usage": {"total_tokens": 7}}',
        "data: [DONE]",
    ]
    result, usage = _client(fake_server).chat_json("s", "u")
    assert result == {"a": 1} and usage == {"total_tokens": 7}


def test_stream_queue_timeout_is_unavailable(fake_server) -> None:
    _FakeSSE.status, _FakeSSE.delay = 200, 0.3
    _FakeSSE.script = [": keep-alive"] * 10  # queued forever, never generating
    with pytest.raises(LLMUnavailable, match="排队"):
        _client(fake_server, first_token=0.5).chat([{"role": "user", "content": "x"}], retries=1)


def test_invalid_json_is_retried_with_frequency_penalty(fake_server) -> None:
    calls: list[dict] = []
    original = _FakeSSE.do_POST

    def recording(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        calls.append(body)
        self.send_response(200)
        self.end_headers()
        text = '{"ok": 1}' if len(calls) > 1 else '{"truncated": ["a", "a", "a'
        self.wfile.write((_delta(text) + "\n\ndata: [DONE]\n\n").encode())

    _FakeSSE.do_POST = recording
    try:
        assert _client(fake_server).chat_json("s", "u")[0] == {"ok": 1}
    finally:
        _FakeSSE.do_POST = original
    assert "frequency_penalty" not in calls[0] and calls[1]["frequency_penalty"] == 0.55


def test_http_errors_are_classified(fake_server) -> None:
    _FakeSSE.status = 401
    with pytest.raises(LLMRejected, match="密钥无效"):
        _client(fake_server).chat([{"role": "user", "content": "x"}])
    _FakeSSE.status = 503
    with pytest.raises(LLMUnavailable):
        _client(fake_server).chat([{"role": "user", "content": "x"}], retries=1)
    _FakeSSE.status = 200


# -- API job --------------------------------------------------------------------------------


class FakeDeepSeek:
    host = "fake"

    def __init__(self) -> None:
        self.users: list[str] = []

    def chat_json(self, system: str, user: str, **kw):
        self.users.append(user)
        return {
            "new_characters": [{"ko": "김미도", "zh": "金美度", "gender": "女", "role": "女主角"}],
            "minor": {"level": "none"},
        }, {"total_tokens": 42}


def _wait(client, auth, job_id: str) -> dict:
    for _ in range(200):
        status = client.get(f"/jobs/{job_id}", headers=auth).json()
        if status["state"] in ("succeeded", "failed"):
            return status
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_glossary_job_end_to_end(tmp_path: Path) -> None:
    raw = tmp_path / "作品" / "第01话" / "raw"
    raw.mkdir(parents=True)
    Image.new("RGB", (400, 800), "white").save(raw / "1.png")
    fake = FakeDeepSeek()
    models = ModelRegistry()
    keyless = ChapterService(models, deepseek_factory=lambda: None)
    service = ChapterService(models, deepseek_factory=lambda: fake)
    auth = {"Authorization": f"Bearer {TOKEN}"}
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    path = str(raw)

    res = client.post("/chapters/glossary", json={"path": path}, headers=auth)
    assert (res.status_code, res.json()["error"]["code"]) == (409, "reviewRequired")

    region = {
        "id": "a",
        "kind": "bubble",
        "origin": "manual",
        "bubbleBox": [10, 10, 300, 200],
        "textBox": None,
        "score": None,
        "review": "confirmed",
        "edited": False,
    }
    rev = client.post(
        "/chapters/regions/edit",
        json={"path": path, "baseRevision": 0, "ops": [{"op": "create", "region": region}]},
        headers=auth,
    ).json()["revision"]
    client.post("/chapters/review", json={"path": path, "baseRevision": rev, "complete": True}, headers=auth)
    service.store.update(
        service.layout(path),
        lambda d: d.model_copy(
            update={
                "ocr": {"engine": "x", "language": "ko", "ran_at": "2026-01-01T00:00:00Z"},
                "regions": [d.regions[0].model_copy(update={"source_text": "미도 씨…"})],
            }
        ),
    )

    with pytest.raises(Exception, match="DeepSeek API Key"):
        keyless.start_glossary(path)

    job = client.post("/chapters/glossary", json={"path": path}, headers=auth)
    assert job.status_code == 202 and _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    assert "[1]（对白）미도 씨…" in fake.users[0]

    state = client.post("/series/glossary", json={"path": path}, headers=auth).json()
    assert state["chapterKey"] == "第01话"
    assert state["seriesRoot"] == str((tmp_path / "作品").resolve())
    assert [c["zh"] for c in state["glossary"]["characters"]] == ["金美度"]
    assert (tmp_path / "作品" / ".comic_translate" / "glossary.json").exists()

    mido = state["glossary"]["characters"][0]
    edit = {
        "path": path,
        "baseRevision": state["glossary"]["revision"],
        "ops": [{"op": "upsert", "kind": "character", "character": {**mido, "zh": "金美都"}}],
    }
    after = client.post("/series/glossary/edit", json=edit, headers=auth).json()
    assert after["characters"][0]["zh"] == "金美都" and after["characters"][0]["locked"]
    stale = client.post("/series/glossary/edit", json=edit, headers=auth)
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "conflict")


def test_old_chapter_keys_with_version_folder_still_match(tmp_path: Path) -> None:
    """A check stored as "第01话/raw" applies to the same chapter copied without its raw/ folder."""
    from datetime import UTC, datetime

    from kutoon_engine.glossary import GlossaryStore
    from kutoon_engine.schemas import ChapterCheck, Glossary, MinorFlag

    root = tmp_path / "作品"
    (root / "第01话").mkdir(parents=True)
    store = GlossaryStore()
    check = ChapterCheck(extracted_at=datetime.now(UTC), minor=MinorFlag.NONE)
    store.update(root, lambda g: g.model_copy(update={"chapters": {"第01话/raw": check}}))
    assert Glossary.model_validate_json(store.path(root).read_text(encoding="utf-8")).chapters.keys() == {"第01话/raw"}
    assert store.load(root).chapters.keys() == {chapter_key(root / "第01话")} == {"第01话"}


def test_sfx_dictionary_keeps_several_renderings_per_sfx(tmp_path: Path) -> None:
    from kutoon_engine.schemas import SfxDelete, SfxUpsert
    from kutoon_engine.sfx import SfxDictionaryStore
    from kutoon_engine.sfx.dictionary import SfxConflict, SfxEditError

    store = SfxDictionaryStore(tmp_path)
    base = store.state("ko")
    assert base.revision == 0 and any(e.ko == "하아" and e.origin == "builtin" for e in base.entries)
    assert store.snap("ko", "덥썩") == "덥석", "one letter off a known SFX"
    assert store.snap("ko", "춉..") == "츕..", "trailing dots are kept"
    assert store.snap("ko", "뻐뻑") == "뻐뻑", "nothing clearly close: unchanged"

    # A second rendering is added next to the built-in one, and listed first (most recent).
    after = store.edit("ko", 0, [SfxUpsert(ko="하아…", zh="呻吟……"), SfxUpsert(ko="파스스", zh="簌簌")])
    haa = [e for e in after.entries if e.ko == "하아"]
    assert [(e.zh, e.origin) for e in haa] == [("呻吟……", "user"), ("哈啊", "builtin")]
    assert [e.zh for e in store.lookup("ko")("하아..")] == ["呻吟……", "哈啊"]
    assert store.snap("ko", "파스슥") == "파스스", "user entries take part in snapping"

    # Using the built-in rendering again moves it to the front (it becomes the user's choice).
    again = store.edit("ko", after.revision, [SfxUpsert(ko="하아", zh="哈啊")])
    assert [e.zh for e in again.entries if e.ko == "하아"] == ["哈啊", "呻吟……"]
    assert next(e for e in again.entries if e.ko == "하아").meaning == "喘息", "built-in meaning carried over"

    with pytest.raises(SfxConflict):
        store.edit("ko", 0, [SfxUpsert(ko="휙", zh="嗖")])
    # Removing one rendering keeps the others; a built-in one is hidden, not lost for good.
    removed = store.edit("ko", again.revision, [SfxDelete(ko="하아", zh="哈啊")])
    assert [e.zh for e in removed.entries if e.ko == "하아"] == ["呻吟……"]
    restored = store.edit("ko", removed.revision, [SfxUpsert(ko="하아", zh="哈啊")])
    assert {e.zh for e in restored.entries if e.ko == "하아"} == {"哈啊", "呻吟……"}
    with pytest.raises(SfxEditError):
        store.edit("ko", restored.revision, [SfxDelete(ko="없는말")])


def test_replacement_rules_apply_in_order_and_validate(tmp_path: Path) -> None:
    from pydantic import ValidationError

    from kutoon_engine.rules import RulesConflict, RulesStore, apply_rules
    from kutoon_engine.schemas import ReplaceRule

    rules = [
        ReplaceRule(find="英儿", replace="小英"),
        ReplaceRule(find=r"…{3,}", replace="……", regex=True),
        ReplaceRule(find="小英", replace="X", enabled=False),
    ]
    assert apply_rules("英儿，等等…………", rules) == "小英，等等……"
    assert apply_rules(None, rules) is None
    assert apply_rules("美度小姐", [ReplaceRule(find=r"(.)度小姐", replace="$1度", regex=True)]) == "美度"
    with pytest.raises(ValidationError):
        ReplaceRule(find="(unclosed", regex=True)

    store = RulesStore()
    saved = store.save(tmp_path, 0, rules)
    assert saved.revision == 1 and store.load(tmp_path).rules == rules
    with pytest.raises(RulesConflict):
        store.save(tmp_path, 0, [])


def test_work_languages_default_validate_and_convert(tmp_path: Path) -> None:
    from kutoon_engine.language import convert
    from kutoon_engine.work import WorkConflict, WorkSettingsError, WorkStore

    store = WorkStore()
    state = store.state(tmp_path)
    assert not state.saved and state.settings.source_language == "ko" and state.settings.target_language == "zh-Hans"
    assert {o.code for o in state.sources if not o.supported} == {"ja", "en", "zh"}
    with pytest.raises(WorkSettingsError):
        store.save(tmp_path, 0, "ja", "zh-Hans")  # not supported yet
    saved = store.save(tmp_path, 0, "ko", "zh-TW")
    assert saved.saved and saved.settings.target_language == "zh-TW" and saved.settings.revision == 1
    with pytest.raises(WorkConflict):
        store.save(tmp_path, 0, "ko", "zh-Hans")

    assert convert("软件里的信息", "zh-TW") == "軟體裡的資訊"
    assert convert("肉钱我给你放进去了", "zh-Hant") == "肉錢我給你放進去了"
    assert convert("简体", "zh-Hans") == "简体" and convert(None, "zh-Hant") is None
    from kutoon_engine.language import convert_any

    assert convert_any("軟體裡的資訊", "zh-Hans") == "软体里的资讯", "back to simplified (word choices stay)"
    assert convert_any("肉錢我給你", "zh-TW") == "肉錢我給你"
