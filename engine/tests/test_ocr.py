from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.ocr import OcrLine, clean_lines, looks_like_sfx
from kutoon_engine.ocr.text import normalize_line
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import RegionKind

from .conftest import TOKEN


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("웃, 진짜••·", "웃, 진짜…"),
        ("흣, 사람• • •", "흣, 사람…"),
        ("자꾸 왜…..", "자꾸 왜…"),
        ("그만 좀.. 빨아.", "그만 좀… 빨아."),
        ("괜찮을 것… 같아.", "괜찮을 것… 같아."),
        ("  두  칸   ", "두 칸"),
        ("너무, 후으•", "너무, 후으…"),  # Windows OCR: one bullet for an ellipsis
        ("여긴• 어디지.", "여긴… 어디지."),
    ],
)
def test_normalize_line(raw: str, clean: str) -> None:
    assert normalize_line(raw) == clean


def test_clean_lines_orders_and_drops_noise() -> None:
    lines = [
        OcrLine("되는데….", 0.5, top=0.70, left=0.2),
        OcrLine("/", 1.0, top=0.05, left=0.0),
        OcrLine("어, 진짜요?", 1.0, top=0.10, left=0.3),
        OcrLine("안 챙겨주셔도", 0.3, top=0.40, left=0.1),
    ]
    assert clean_lines(lines) == ("어, 진짜요?\n안 챙겨주셔도\n되는데…", 0.3)
    assert clean_lines([OcrLine("/", 1.0, 0, 0)]) == (None, None)
    assert clean_lines([OcrLine("• • • • .", 0.4, 0, 0)]) == ("…", 0.4), "a dots-only bubble means silence"


@pytest.mark.parametrize(
    ("kind", "text", "expected"),
    [
        (RegionKind.TEXT, None, True),  # unreadable stylized lettering
        (RegionKind.TEXT, "저벅", True),
        (RegionKind.TEXT, "YoloK", True),  # garbage, no Hangul
        (RegionKind.TEXT, "원작 김살구 | 그림 비유비", False),  # credits: real text
        (RegionKind.BUBBLE, "하아…", False),  # short dialogue in a bubble is still dialogue
        (RegionKind.BUBBLE, None, True),  # nothing readable inside a "bubble": stylized SFX
        (RegionKind.BUBBLE, "…", False),  # a silent "……" bubble is dialogue
        (RegionKind.SFX, None, False),  # already decided
    ],
)
def test_sfx_hint(kind: RegionKind, text: str | None, expected: bool) -> None:
    assert looks_like_sfx(kind, text) is expected


class FakeRecognizer:
    """Reads the crop's top-left pixel: white -> dialogue, anything else -> nothing (like stylized SFX)."""

    name = "fake"

    def __init__(self) -> None:
        self.calls = 0

    def recognize(self, image: Image.Image) -> list[OcrLine]:
        self.calls += 1
        if image.convert("RGB").getpixel((0, 0)) == (255, 255, 255):
            return [OcrLine("안녕… 하세요", 0.9, 0.1, 0.1)]
        return []


class FakeSfxReader:
    """Stands in for the handwriting model: reads every SFX crop as 하아."""

    def __init__(self) -> None:
        self.sizes: list[tuple[int, int]] = []
        self.closed = False

    def read(self, image: Image.Image) -> str | None:
        self.sizes.append(image.size)
        return "하아"

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def chapter(tmp_path: Path) -> Path:
    image = Image.new("RGB", (1000, 2000), (255, 255, 255))
    image.paste((200, 30, 30), (0, 1000, 1000, 2000))  # lower half: "stylized" red area
    image.save(tmp_path / "1.png")
    return tmp_path


@pytest.fixture
def api(chapter: Path):
    models = ModelRegistry()
    recognizer = FakeRecognizer()
    sfx_reader = FakeSfxReader()
    service = ChapterService(
        models, recognizer_factory=lambda languages: recognizer, handwriting_factory=lambda: sfx_reader
    )
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    client.sfx_reader = sfx_reader  # type: ignore[attr-defined]
    return client, {"Authorization": f"Bearer {TOKEN}"}, recognizer


def _seed(client, auth, path: str) -> int:
    ops = [
        {"op": "create", "region": _region("dlg", "bubble", bubble=[100, 100, 500, 400], text=[150, 150, 450, 350])},
        {"op": "create", "region": _region("sfx?", "text", text=[100, 1200, 400, 1400])},
        {"op": "create", "region": _region("sfx", "sfx", text=[100, 1500, 400, 1700])},
        {"op": "create", "region": _region("fixed", "bubble", bubble=[600, 100, 900, 300])},
    ]
    res = client.post("/chapters/regions/edit", json={"path": path, "baseRevision": 0, "ops": ops}, headers=auth)
    assert res.status_code == 200, res.text
    rev = res.json()["revision"]
    fix = {"op": "update", "id": "fixed", "sourceText": "사람이 고친 원문"}
    return client.post(
        "/chapters/regions/edit", json={"path": path, "baseRevision": rev, "ops": [fix]}, headers=auth
    ).json()["revision"]


def _region(rid: str, kind: str, bubble=None, text=None) -> dict:
    return {
        "id": rid,
        "kind": kind,
        "origin": "manual",
        "bubbleBox": bubble,
        "textBox": text,
        "score": None,
        "review": "confirmed",
        "edited": False,
    }


def _wait(client, auth, job_id: str) -> dict:
    for _ in range(200):
        status = client.get(f"/jobs/{job_id}", headers=auth).json()
        if status["state"] in ("succeeded", "failed"):
            return status
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_ocr_requires_a_finished_review(api, chapter: Path) -> None:
    client, auth, _ = api
    res = client.post("/chapters/ocr", json={"path": str(chapter)}, headers=auth)
    assert (res.status_code, res.json()["error"]["code"]) == (409, "reviewRequired")


def test_ocr_fills_text_hints_sfx_and_respects_humans(api, chapter: Path) -> None:
    client, auth, recognizer = api
    path = str(chapter)
    rev = _seed(client, auth, path)
    client.post("/chapters/review", json={"path": path, "baseRevision": rev, "complete": True}, headers=auth)

    job = client.post("/chapters/ocr", json={"path": path}, headers=auth)
    assert job.status_code == 202
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"

    doc = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    by_id = {r["id"]: r for r in doc["regions"]}
    assert doc["ocr"]["engine"] == "fake"
    assert by_id["dlg"]["sourceText"] == "안녕… 하세요" and by_id["dlg"]["ocrConfidence"] == 0.9
    assert not by_id["dlg"]["sfxHint"]
    # Unreadable by the text OCR: the source is what the handwriting model read (below), a word of
    # the SFX dictionary, so the region becomes an SFX.
    assert by_id["sfx?"]["sourceText"] == "하아" and by_id["sfx?"]["kind"] == "sfx"
    assert by_id["sfx"]["sourceText"] == "하아", "SFX regions skip the text OCR"
    assert by_id["fixed"]["sourceText"] == "사람이 고친 원문" and by_id["fixed"]["textEdited"]
    # dlg: read on the first try; sfx?: enhanced crop empty -> retried with the plain crop.
    # The SFX region and the human-corrected one are never sent to OCR.
    assert recognizer.calls == 3
    # Hand-drawn SFX (the SFX region and the hinted free text) go to the handwriting model.
    assert by_id["sfx"]["sfxRead"] == "하아" and by_id["sfx?"]["sfxRead"] == "하아"
    assert by_id["dlg"]["sfxRead"] is None and by_id["fixed"]["sfxRead"] is None
    reader = client.sfx_reader
    assert len(reader.sizes) == 2 and reader.closed, "the model is released after the job"
    assert reader.sizes[0] == (300 + 32, 200 + 32), "text box plus the evaluated margin"

    # How each was read is recorded: printed dialogue, drawn SFX; the typed one was not read.
    glyphs = {rid: r["glyphs"] for rid, r in by_id.items()}
    assert glyphs == {"dlg": "print", "sfx?": "drawn", "sfx": "drawn", "fixed": None}

    # A person says otherwise (handwritten dialogue, a printed SFX): just those are read again so.
    ops = [{"op": "update", "id": "dlg", "glyphs": "drawn"}, {"op": "update", "id": "sfx", "glyphs": "print"}]
    rev = client.post(
        "/chapters/regions/edit", json={"path": path, "baseRevision": doc["revision"], "ops": ops}, headers=auth
    ).json()["revision"]
    calls = recognizer.calls
    job = client.post("/chapters/ocr", json={"path": path, "regionIds": ["dlg", "sfx"]}, headers=auth)
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    doc = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    again = {r["id"]: r for r in doc["regions"]}
    assert again["dlg"]["sourceText"] == "하아" and again["dlg"]["glyphs"] == "drawn", "read by the handwriting model"
    assert again["sfx"]["glyphs"] == "print" and again["sfx"]["glyphsEdited"]
    assert recognizer.calls > calls, "the printed SFX went to the text OCR"
    assert again["fixed"]["sourceText"] == "사람이 고친 원문", "only the regions asked for"
    assert doc["revision"] > rev

    # Accepting the hint (kind -> sfx) clears it; dismissing keeps the kind.
    ops = [{"op": "update", "id": "sfx?", "kind": "sfx"}]
    after = client.post(
        "/chapters/regions/edit", json={"path": path, "baseRevision": doc["revision"], "ops": ops}, headers=auth
    ).json()
    accepted = next(r for r in after["regions"] if r["id"] == "sfx?")
    assert accepted["kind"] == "sfx" and not accepted["sfxHint"]


def test_handwriting_cleaning_keeps_only_korean() -> None:
    from kutoon_engine.ocr.handwriting import clean_reading

    assert clean_reading("\\츕") == "츕"
    assert clean_reading("2021.01.17") is None, "invented text on a crop without lettering"
    assert clean_reading("아야-!") == "아야-!"
    assert clean_reading("헤" * 30) == "헤헤헤"


def test_handwritten_dialogue_becomes_source_text(chapter: Path) -> None:
    """Free text Vision cannot read and the handwriting model reads as a sentence (dialogue
    written beside a bubble, 1_1화 #70) gets that reading as its source text, not as an SFX."""
    from kutoon_engine.review.service import looks_like_sentence

    assert looks_like_sentence("그러니까잠되잘오고.") and looks_like_sentence("잘 자요")
    assert not looks_like_sentence("움즬") and not looks_like_sentence("하아") and not looks_like_sentence(None)

    class Handwriting(FakeSfxReader):
        def read(self, image):
            super().read(image)
            return "그러니까 잠도 잘 오고…"

    models = ModelRegistry()
    service = ChapterService(
        models, recognizer_factory=lambda languages: FakeRecognizer(), handwriting_factory=Handwriting
    )
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    auth = {"Authorization": f"Bearer {TOKEN}"}
    path = str(chapter)
    rev = _seed(client, auth, path)
    client.post("/chapters/review", json={"path": path, "baseRevision": rev, "complete": True}, headers=auth)
    job = client.post("/chapters/ocr", json={"path": path}, headers=auth)
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    by_id = {
        r["id"]: r
        for r in client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]["regions"]
    }
    assert by_id["sfx?"]["sourceText"] == "그러니까 잠도 잘 오고…" and not by_id["sfx?"]["sfxHint"]
    assert by_id["sfx?"]["sfxRead"] is None
    assert by_id["sfx"]["sfxRead"] == "그러니까 잠도 잘 오고…", "real SFX regions keep the reading as a hint"


def test_suggestions_are_checked_against_names_and_the_sfx_dictionary() -> None:
    from kutoon_engine.ocr.sfx import settle_hints, sfx_hint_reason
    from kutoon_engine.schemas import RegionOrigin, ReviewRegion

    def region(rid: str, text: str) -> ReviewRegion:
        return ReviewRegion(
            id=rid,
            kind=RegionKind.TEXT,
            origin=RegionOrigin.AUTO,
            bubble_box=None,
            text_box=[0, 0, 9, 9],
            score=0.9,
            source_text=text,
            sfx_hint=True,
            sfx_hint_reason=sfx_hint_reason(RegionKind.TEXT, text),
        )

    assert sfx_hint_reason(RegionKind.TEXT, "이건율") == "short"
    assert sfx_hint_reason(RegionKind.BUBBLE, None) == "unread"
    name, word, other = region("n", "이건율"), region("w", "쾅!!"), region("o", "흐읍")
    settled = settle_hints([name, word, other], {"이건율"}, lambda text: text.startswith("쾅"))
    assert not settled[0].sfx_hint and settled[0].kind is RegionKind.TEXT  # a caller's name, not a sound
    assert settled[1].kind is RegionKind.SFX and not settled[1].sfx_hint  # a dictionary word: an SFX
    assert settled[2].sfx_hint and settled[2].sfx_hint_reason == "short"  # still for a person to decide
