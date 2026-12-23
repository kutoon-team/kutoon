from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.glossary.extract import merge
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import (
    ChapterCheck,
    Gender,
    Glossary,
    MinorFlag,
    RegionKind,
    RegionOrigin,
    ReviewRegion,
    TranslateFrom,
)
from kutoon_engine.translate.draft import build_prompt, clean_output, glossary_hits, problem

from .conftest import TOKEN


def _glossary() -> Glossary:
    g = merge(
        Glossary(),
        {
            "new_characters": [
                {
                    "ko": "김미도",
                    "zh": "金美度",
                    "gender": "女",
                    "role": "女主角",
                    "aliases": [{"ko": "미도", "zh": "美度"}],
                },
                {"ko": "이영", "zh": "李英", "gender": "男", "role": "弟弟"},
            ],
            "new_terms": [{"ko": "시그마", "zh": "西格玛", "type": "org"}],
            "addresses": [{"from": "이영", "to": "김미도", "ko": "누나", "zh": "姐姐"}],
        },
        "ch",
    )
    return g


def _region(rid: str, text: str, kind=RegionKind.BUBBLE) -> ReviewRegion:
    return ReviewRegion(
        id=rid,
        kind=kind,
        origin=RegionOrigin.AUTO,
        bubble_box=[0, 0, 10, 10],
        text_box=None,
        score=0.9,
        source_text=text,
    )


def test_hits_are_only_what_occurs_longest_first() -> None:
    hits = glossary_hits(_glossary(), "김미도, 누나 말 들어.")
    assert [t[:2] for t in hits.terms] == [("김미도", "金美度"), ("미도", "美度"), ("누나", "姐姐")]
    assert [c.ko for c in hits.people] == ["김미도"]
    assert glossary_hits(_glossary(), "아무도 없어").terms == []


def test_prompt_combines_terms_context_and_style() -> None:
    prompt = build_prompt(_region("b", "미도야, 시그마가 왔어."), [_region("a", "잘 들어라.")], _glossary())
    assert "参考下面的翻译：\n시그마 翻译成 西格玛\n미도 翻译成 美度" in prompt
    assert "<context>\n人物：김미도（金美度）：女，女主角\n前文（对白）：잘 들어라.\n</context>" in prompt
    assert prompt.rstrip().endswith("미도야, 시그마가 왔어.")
    assert "不要委婉化" in prompt
    bare = build_prompt(_region("x", "하아…"), [], Glossary())
    assert "<context>" not in bare and "参考下面的翻译" not in bare


@pytest.mark.parametrize(
    ("raw", "clean", "issue"),
    [
        ("译文：听好了，金美度。", "听好了，金美度。", None),
        ("“哈啊……”", "哈啊……", None),
        ("最近\n\n一天之内", "最近\n一天之内", None),
        ("听好了 미도", "听好了 미도", "untranslated Korean"),
        ("", "", "empty"),
        ("啊" * 25, "啊" * 25, "repetition"),
        ("不要 不要 不要 不要", "不要 不要 不要 不要", "repetition"),
    ],
)
def test_clean_and_check(raw: str, clean: str, issue: str | None) -> None:
    assert clean_output(raw) == clean
    assert problem(clean_output(raw)) == issue


class FakeMlx:
    model = "fake-hymt"

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.lock = __import__("threading").Lock()

    def chat(self, messages, **kw):
        prompt = messages[0]["content"]
        with self.lock:
            self.prompts.append(prompt)
            first_try = sum(1 for p in self.prompts if p == prompt) == 1
        if "실패" in prompt:
            return "仍然 실패", {}
        if "재시도" in prompt and first_try:
            return "没翻 재시도", {}  # leftover Korean -> retried
        return "译：中文译文", {}


def _wait(client, auth, job_id: str) -> dict:
    for _ in range(300):
        status = client.get(f"/jobs/{job_id}", headers=auth).json()
        if status["state"] in ("succeeded", "failed"):
            return status
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_draft_job_gates_and_results(tmp_path: Path) -> None:
    raw = tmp_path / "作品" / "第01话" / "raw"
    raw.mkdir(parents=True)
    Image.new("RGB", (400, 4000), "white").save(raw / "1.png")
    fake = FakeMlx()
    models = ModelRegistry()
    service = ChapterService(models, mlx_factory=lambda: fake)
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    auth = {"Authorization": f"Bearer {TOKEN}"}
    path = str(raw)
    layout = service.layout(path)

    regions = [
        _region("a", "잘 들어라, 김미도."),
        _region("b", "재시도"),
        _region("c", "실패"),
        _region("sfx", "저벅", RegionKind.SFX).model_copy(update={"translate_from": TranslateFrom.PICTURE}),
        _region("sfx-text", "쿵", RegionKind.SFX),  # by default translated from its text: drafted
        _region("hint", "문결", RegionKind.TEXT).model_copy(update={"sfx_hint": True, "text_box": [0, 0, 5, 5]}),
        _region("fixed", "고쳤어").model_copy(update={"draft_text": "人工改过", "draft_edited": True}),
        _region("empty", ""),
    ]
    now = datetime.now(UTC)
    service.store.update(
        layout,
        lambda d: d.model_copy(
            update={"regions": regions, "reviewed_at": now, "ocr": {"engine": "x", "language": "ko", "ran_at": now}}
        ),
    )

    res = client.post("/chapters/draft", json={"path": path}, headers=auth)
    assert (res.status_code, res.json()["error"]["code"]) == (409, "reviewRequired"), "glossary/minors check first"

    root = tmp_path / "作品"
    service.glossaries.update(
        root,
        lambda g: _glossary().model_copy(
            update={"chapters": {"第01话/raw": ChapterCheck(extracted_at=now, minor=MinorFlag.HIT, minor_evidence="…")}}
        ),
    )
    res = client.post("/chapters/draft", json={"path": path}, headers=auth)
    assert (res.status_code, res.json()["error"]["code"]) == (409, "blocked"), "minors hit: never translated"

    service.glossaries.update(
        root,
        lambda g: g.model_copy(
            update={"chapters": {"第01话/raw": ChapterCheck(extracted_at=now, minor=MinorFlag.NONE)}}
        ),
    )
    job = client.post("/chapters/draft", json={"path": path}, headers=auth)
    assert job.status_code == 202
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"

    doc = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    by_id = {r["id"]: r for r in doc["regions"]}
    assert by_id["a"]["draftText"] and by_id["a"]["draftSource"] == "잘 들어라, 김미도."
    assert by_id["b"]["draftText"] == "中文译文", "leftover Korean on the first try is retried"
    assert by_id["c"]["draftText"] is None, "still Korean after retries: no draft rather than a bad one"
    assert by_id["sfx"]["draftText"] is None, "an SFX read from the picture is not drafted"
    assert by_id["fixed"]["draftText"] == "人工改过"
    # A suggested SFX is drafted as its kind until a person decides (the fake leaves it Korean).
    assert by_id["hint"]["draftText"] is None
    assert doc["draft"]["drafted"] + doc["draft"]["failed"] == 5, "a, b, c, hint and the SFX from its text"
    assert any("김미도 翻译成 金美度" in p for p in fake.prompts)
    assert not any("저벅" in p.rsplit("\n", 1)[-1] for p in fake.prompts), "the picture's SFX is not drafted"
    assert any("쿵" in p.rsplit("\n", 1)[-1] for p in fake.prompts), "the text's SFX is"

    edit = {"path": path, "baseRevision": doc["revision"], "ops": [{"op": "update", "id": "a", "draftText": "我改的"}]}
    after = client.post("/chapters/regions/edit", json=edit, headers=auth).json()
    region_a = next(r for r in after["regions"] if r["id"] == "a")
    assert region_a["draftText"] == "我改的" and region_a["draftEdited"]
    assert Gender.FEMALE  # keep import used
