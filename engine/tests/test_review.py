from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.detect import Detection, RegionClass
from kutoon_engine.detect.grouping import Region
from kutoon_engine.detect.grouping import RegionKind as GroupKind
from kutoon_engine.review import EditError, RegionStore, apply_ops, merge_detection
from kutoon_engine.review.service import ChapterService
from kutoon_engine.review.store import RevisionConflict
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import (
    ChapterRegions,
    DetectionInfo,
    RegionCreate,
    RegionDelete,
    RegionKind,
    RegionOrigin,
    RegionUpdate,
    ReviewRegion,
    ReviewState,
)
from kutoon_engine.strip import build_layout

from .conftest import TOKEN

W, H = 1000.0, 5000.0
INFO = DetectionInfo(model="test", normalization="none", ran_at=datetime(2026, 1, 1, tzinfo=UTC))


def region(rid: str, box: list[float], *, kind=RegionKind.TEXT, origin=RegionOrigin.AUTO, **kw) -> ReviewRegion:
    bubble = box if kind is RegionKind.BUBBLE else None
    text = None if kind is RegionKind.BUBBLE else box
    return ReviewRegion(id=rid, kind=kind, origin=origin, bubble_box=bubble, text_box=text, score=0.9, **kw)


def doc(*regions: ReviewRegion, suppressed=()) -> ChapterRegions:
    return ChapterRegions(
        revision=1, layout_hash="x", detection=None, regions=list(regions), suppressed=list(suppressed)
    )


# -- edits ------------------------------------------------------------------------


def test_update_geometry_marks_auto_region_edited_and_reorders() -> None:
    d = doc(region("a", [0, 100, 200, 200]), region("b", [0, 300, 200, 400]))
    out = apply_ops(d, [RegionUpdate(id="a", text_box=[0, 500, 200, 600])], W, H)
    assert [r.id for r in out.regions] == ["b", "a"]
    assert out.regions[1].edited is True
    assert d.regions[0].edited is False, "input document must not be mutated"


def test_confirming_is_not_an_edit() -> None:
    out = apply_ops(doc(region("a", [0, 100, 200, 200])), [RegionUpdate(id="a", review=ReviewState.CONFIRMED)], W, H)
    assert out.regions[0].review is ReviewState.CONFIRMED and out.regions[0].edited is False


def test_boxes_are_normalized_and_clamped() -> None:
    out = apply_ops(doc(), [RegionCreate(region=region("m", [1200, 300, -50, 100], origin=RegionOrigin.MANUAL))], W, H)
    assert out.regions[0].text_box == [0.0, 100.0, 1000.0, 300.0]


@pytest.mark.parametrize(
    "op",
    [
        RegionUpdate(id="missing", review=ReviewState.CONFIRMED),
        RegionDelete(id="missing"),
        RegionCreate(region=region("a", [0, 0, 50, 50])),  # duplicate id
        RegionUpdate(id="a", text_box=[10, 10, 12, 12]),  # degenerate box
        RegionUpdate(id="a", clear_text_box=True),  # text region without a text box
    ],
)
def test_invalid_ops_are_rejected_atomically(op) -> None:
    d = doc(region("a", [0, 100, 200, 200]))
    with pytest.raises(EditError):
        apply_ops(d, [RegionUpdate(id="a", review=ReviewState.CONFIRMED), op], W, H)


def test_kind_change_bubble_to_sfx_keeps_the_box() -> None:
    d = doc(region("a", [0, 100, 200, 200], kind=RegionKind.BUBBLE))
    out = apply_ops(d, [RegionUpdate(id="a", kind=RegionKind.SFX)], W, H)
    r = out.regions[0]
    assert (r.kind, r.text_box, r.bubble_box, r.edited) == (RegionKind.SFX, [0, 100, 200, 200], None, True)


def test_delete_suppresses_auto_box_and_undo_restores() -> None:
    a = region("a", [0, 100, 200, 200])
    deleted = apply_ops(doc(a), [RegionDelete(id="a")], W, H)
    assert deleted.regions == [] and deleted.suppressed == [[0, 100, 200, 200]]
    restored = apply_ops(deleted, [RegionCreate(region=a)], W, H)
    assert [r.id for r in restored.regions] == ["a"] and restored.suppressed == []


def test_deleting_manual_region_suppresses_nothing() -> None:
    out = apply_ops(doc(region("m", [0, 0, 50, 50], origin=RegionOrigin.MANUAL)), [RegionDelete(id="m")], W, H)
    assert out.suppressed == []


# -- merge ------------------------------------------------------------------------


def det_region(box: tuple[float, float, float, float], kind=GroupKind.FREE) -> Region:
    return Region(kind=kind, text_box=box, bubble_box=box if kind is GroupKind.BUBBLE else None, score=0.8)


def test_merge_replaces_pending_auto_but_keeps_human_work() -> None:
    d = doc(
        region("old-pending", [0, 0, 100, 100]),
        region("confirmed", [0, 1000, 100, 1100], review=ReviewState.CONFIRMED),
        region("edited", [0, 2000, 100, 2100], edited=True),
        region("manual", [0, 3000, 100, 3100], origin=RegionOrigin.MANUAL),
        suppressed=[[0, 4000, 100, 4100]],
    )
    detected = [
        det_region((0, 0, 100, 100)),  # replaces old-pending
        det_region((0, 1002, 100, 1100)),  # overlaps confirmed: skipped
        det_region((0, 2000, 100, 2100)),  # overlaps edited: skipped
        det_region((5, 3005, 95, 3095)),  # inside manual: skipped
        det_region((0, 4001, 100, 4100)),  # user deleted this before: skipped
        det_region((0, 4500, 100, 4600), GroupKind.BUBBLE),  # new
    ]
    out = merge_detection(d, detected, INFO)
    ids = [r.id for r in out.regions]
    assert "old-pending" not in ids
    assert ids[1:4] == ["confirmed", "edited", "manual"]
    new = [r for r in out.regions if r.id not in {"confirmed", "edited", "manual"}]
    assert [(r.kind, r.text_box[1]) for r in new] == [(RegionKind.TEXT, 0.0), (RegionKind.BUBBLE, 4500.0)]
    assert out.detection == INFO


# -- store ------------------------------------------------------------------------


@pytest.fixture
def chapter(tmp_path: Path) -> Path:
    for i in range(3):
        # Textured, not flat: the post-filter rightly drops "text" found in flat areas.
        Image.effect_noise((1000, 2000), 60).convert("RGB").save(tmp_path / f"{i + 1}.png")
    return tmp_path


def test_store_bumps_revision_and_detects_conflicts(chapter: Path) -> None:
    layout = build_layout(chapter)
    store = RegionStore()
    assert store.load(layout).revision == 0
    first = store.update(layout, lambda d: d, base_revision=0)
    assert first.revision == 1
    assert json.loads(RegionStore.path(chapter).read_text(encoding="utf-8"))["revision"] == 1
    with pytest.raises(RevisionConflict) as info:
        store.update(layout, lambda d: d, base_revision=0)
    assert info.value.current.revision == 1
    assert not list((chapter / ".comic_translate").glob("*.tmp")), "no temp files left behind"


# -- API --------------------------------------------------------------------------


class FakeDetector:
    """Finds one bubble with text near the top of every 1000 px band, like a too-eager model."""

    def detect(self, images, min_score: float = 0.0):
        return [
            [
                Detection(RegionClass.BUBBLE, 0.9, (100.0, 100.0, 500.0, 400.0)),
                Detection(RegionClass.TEXT_BUBBLE, 0.8, (150.0, 150.0, 450.0, 350.0)),
            ]
            for _ in images
        ]


@pytest.fixture
def api(chapter: Path) -> tuple[TestClient, dict[str, str]]:
    models = ModelRegistry()
    service = ChapterService(models)
    service._detector = FakeDetector()  # type: ignore[assignment]
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    return client, {"Authorization": f"Bearer {TOKEN}"}


def _wait_job(client: TestClient, auth: dict[str, str], job_id: str) -> dict:
    for _ in range(200):
        status = client.get(f"/jobs/{job_id}", headers=auth).json()
        if status["state"] in ("succeeded", "failed"):
            return status
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_review_flow_end_to_end(api, chapter: Path) -> None:
    client, auth = api
    path = str(chapter)

    state = client.post("/chapters/state", json={"path": path}, headers=auth).json()
    assert state["regions"]["revision"] == 0 and state["regions"]["regions"] == [] and not state["stale"]

    job = client.post("/chapters/detect", json={"path": path}, headers=auth)
    assert job.status_code == 202
    status = _wait_job(client, auth, job.json()["id"])
    assert status["state"] == "succeeded", status

    regions = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    assert regions["revision"] == 1 and regions["detection"]["model"] == "ctbd-rtdetr-v2"
    found = regions["regions"]
    assert found and all(r["kind"] == "bubble" and r["textBox"] for r in found)

    first = found[0]["id"]
    edit = {
        "path": path,
        "baseRevision": 1,
        "ops": [{"op": "update", "id": first, "review": "confirmed"}, {"op": "delete", "id": found[-1]["id"]}],
    }
    res = client.post("/chapters/regions/edit", json=edit, headers=auth)
    assert res.status_code == 200, res.text
    after = res.json()
    assert after["revision"] == 2 and after["regions"][0]["review"] == "confirmed"
    assert len(after["regions"]) == len(found) - 1 and len(after["suppressed"]) == 1

    stale = client.post("/chapters/regions/edit", json=edit, headers=auth)
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "conflict")

    bad = {**edit, "baseRevision": 2, "ops": [{"op": "update", "id": "nope", "review": "confirmed"}]}
    res = client.post("/chapters/regions/edit", json=bad, headers=auth)
    assert (res.status_code, res.json()["error"]["code"]) == (400, "invalidRequest")

    # Re-detection keeps the confirmed region and does not resurrect the deleted one.
    _wait_job(client, auth, client.post("/chapters/detect", json={"path": path}, headers=auth).json()["id"])
    again = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]["regions"]
    assert first in [r["id"] for r in again]
    assert len(again) == len(found) - 1

    # Asked for: re-detection that brings the deleted box back (and forgets the suppression).
    body = {"path": path, "restoreDeleted": True}
    _wait_job(client, auth, client.post("/chapters/detect", json=body, headers=auth).json()["id"])
    restored = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    assert len(restored["regions"]) == len(found) and restored["suppressed"] == []


def test_job_events_stream_ends_with_final_state(api, chapter: Path) -> None:
    client, auth = api
    job_id = client.post("/chapters/detect", json={"path": str(chapter)}, headers=auth).json()["id"]
    events = []
    with client.stream("GET", f"/jobs/{job_id}/events", headers=auth) as res:
        assert res.headers["content-type"].startswith("text/event-stream")
        for line in res.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line.removeprefix("data: ")))
    assert events[-1]["state"] == "succeeded"
    assert {e["stage"] for e in events} >= {"detect", "done"}


def test_unknown_job_is_404(api) -> None:
    client, auth = api
    assert client.get("/jobs/nope", headers=auth).status_code == 404
    assert client.get("/jobs/nope/events", headers=auth).status_code == 404


# -- chapter-level review ---------------------------------------------------------


def test_finishing_review_confirms_everything_and_survives_redetection(api, chapter: Path) -> None:
    client, auth = api
    path = str(chapter)
    _wait_job(client, auth, client.post("/chapters/detect", json={"path": path}, headers=auth).json()["id"])
    regions = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    assert regions["reviewedAt"] is None

    done = client.post(
        "/chapters/review", json={"path": path, "baseRevision": regions["revision"], "complete": True}, headers=auth
    ).json()
    assert done["reviewedAt"] is not None
    assert all(r["review"] == "confirmed" for r in done["regions"])

    # Same detections again: nothing new, the chapter stays reviewed and keeps its region ids.
    _wait_job(client, auth, client.post("/chapters/detect", json={"path": path}, headers=auth).json()["id"])
    again = client.post("/chapters/state", json={"path": path}, headers=auth).json()["regions"]
    assert again["reviewedAt"] is not None
    assert [r["id"] for r in again["regions"]] == [r["id"] for r in done["regions"]]

    reopened = client.post(
        "/chapters/review", json={"path": path, "baseRevision": again["revision"], "complete": False}, headers=auth
    ).json()
    assert reopened["reviewedAt"] is None and all(r["review"] == "confirmed" for r in reopened["regions"])


def test_new_detections_reopen_a_reviewed_chapter() -> None:
    d = doc(region("a", [0, 0, 100, 100], review=ReviewState.CONFIRMED)).model_copy(update={"reviewed_at": INFO.ran_at})
    unchanged = merge_detection(d, [det_region((0, 0, 100, 100))], INFO)
    assert unchanged.reviewed_at == INFO.ran_at
    grown = merge_detection(d, [det_region((0, 0, 100, 100)), det_region((0, 900, 100, 1000))], INFO)
    assert grown.reviewed_at is None and len(grown.regions) == 2


def test_typeset_adjustments_are_set_replaced_and_cleared() -> None:
    from kutoon_engine.review.edits import apply_ops
    from kutoon_engine.schemas import ChapterRegions, RegionUpdate, TypesetStyle

    region = ReviewRegion(
        id="a", kind=RegionKind.BUBBLE, origin=RegionOrigin.AUTO, bubble_box=[0, 0, 100, 100], text_box=None, score=0.9
    )
    doc = ChapterRegions(revision=1, layout_hash="x", detection=None, regions=[region], suppressed=[])
    style = TypesetStyle(font="PingFangSC-Regular", size=40, rotation=-5, offset_y=8)
    doc = apply_ops(doc, [RegionUpdate(id="a", typeset=style)], 1000, 1000)
    assert doc.regions[0].typeset == style and not doc.regions[0].edited, "lettering is not geometry"
    doc = apply_ops(doc, [RegionUpdate(id="a", typeset=TypesetStyle())], 1000, 1000)
    assert doc.regions[0].typeset is None, "an empty style means automatic"
    doc = apply_ops(doc, [RegionUpdate(id="a", typeset=style)], 1000, 1000)
    doc = apply_ops(doc, [RegionUpdate(id="a", clear_typeset=True)], 1000, 1000)
    assert doc.regions[0].typeset is None


def test_series_lists_chapters_in_natural_order_with_progress(tmp_path) -> None:
    from PIL import Image

    from kutoon_engine.series import series_state

    work = tmp_path / "作品"
    for name, nested in (("第10话", False), ("第2话", True), ("第1话", False)):
        folder = work / name / ("raw" if nested else "")
        folder.mkdir(parents=True)
        Image.new("RGB", (10, 10)).save(folder / "1.png")
    (work / "译图" / "第1话").mkdir(parents=True)  # exported output is not a chapter
    Image.new("RGB", (10, 10)).save(work / "译图" / "第1话" / "1.jpg")
    (work / "第2话" / "ref").mkdir()
    Image.new("RGB", (10, 10)).save(work / "第2话" / "ref" / "1.png")

    state = series_state(str(work / "第2话" / "raw"))  # any chapter folder finds its work
    assert state.title == "作品"
    assert [c.title for c in state.chapters] == ["第1话", "第2话", "第10话"]
    assert Path(state.chapters[1].path).parts[-2:] == ("第2话", "raw"), "raw/ is used, ref/ is not"
    assert state.chapters[0].exported_at is not None and not state.chapters[0].detected


def test_export_folder_names_follow_the_shared_cases() -> None:
    """Same cases as EngineKit's ExportNaming: both sides must name 译图 folders alike."""
    import json

    from kutoon_engine.naming import export_name

    cases = json.loads((Path(__file__).parents[2] / "shared/fixtures/export_names.json").read_text(encoding="utf-8"))
    for case in cases["cases"]:
        assert export_name(case["title"], case["target"]) == case["expected"], case


def test_the_workflow_is_a_work_setting(tmp_path) -> None:
    from kutoon_engine.review.service import ChapterService
    from kutoon_engine.runtime.models import ModelRegistry

    chapter = tmp_path / "作品" / "1화"
    chapter.mkdir(parents=True)
    from PIL import Image

    Image.new("RGB", (40, 60), "white").save(chapter / "1.png")
    service = ChapterService(ModelRegistry())
    state = service.work_state(str(chapter))
    assert state.settings.workflow == "ai"
    saved = service.save_work(str(chapter), state.settings.revision, "ko", "zh-Hans", "manual")
    assert saved.settings.workflow == "manual"
    kept = service.save_work(str(chapter), saved.settings.revision, "ko", "zh-Hant")
    assert kept.settings.workflow == "manual" and kept.settings.target_language == "zh-Hant"


def test_japanese_is_read_right_to_left_with_ai_or_by_hand(tmp_path, monkeypatch) -> None:
    from dataclasses import replace

    from PIL import Image

    from kutoon_engine import language
    from kutoon_engine.review.geometry import reading_order
    from kutoon_engine.review.service import ChapterService
    from kutoon_engine.runtime.jobs import JobFailure
    from kutoon_engine.runtime.models import ModelRegistry

    boxes = [[10, 10, 50, 60], [200, 12, 240, 58], [100, 200, 150, 260]]
    assert reading_order(boxes, lambda b: b) == [boxes[0], boxes[1], boxes[2]]
    assert reading_order(boxes, lambda b: b, rtl=True) == [boxes[1], boxes[0], boxes[2]]

    chapter = tmp_path / "作品" / "第4话"
    chapter.mkdir(parents=True)
    Image.new("RGB", (40, 60), "white").save(chapter / "1.png")
    service = ChapterService(ModelRegistry())
    state = service.work_state(str(chapter))
    assert {o.code: o.ai for o in state.sources}["ja"] is True
    saved = service.save_work(str(chapter), state.settings.revision, "ja", "zh-Hans", "ai")
    assert saved.settings.source_language == "ja" and saved.settings.workflow == "ai"

    # A language the AI steps do not know yet is translated by hand: they refuse it.
    monkeypatch.setitem(language.SOURCES, "ja", replace(language.SOURCES["ja"], ai=False))
    try:
        service.start_ocr(str(chapter))
    except JobFailure as exc:
        assert "人工翻译" in exc.message
    else:
        raise AssertionError("OCR must refuse a language without AI support")


def test_a_guessed_sfx_is_confirmed_without_editing_it() -> None:
    from kutoon_engine.review.edits import _update
    from kutoon_engine.schemas import RegionKind, RegionOrigin, RegionUpdate, ReviewRegion

    region = ReviewRegion(
        id="s",
        kind=RegionKind.SFX,
        origin=RegionOrigin.AUTO,
        bubble_box=None,
        text_box=[0, 0, 9, 9],
        score=0.9,
        translation="嘭",
        sfx_guessed=True,
    )
    done = _update(region, RegionUpdate(id="s", sfx_confirmed=True))
    assert not done.sfx_guessed and done.translation == "嘭" and not done.translation_edited


def test_glyphs_set_in_the_review_survive_a_new_detection() -> None:
    from kutoon_engine.schemas import Glyphs

    set_by_hand = region("drawn", [0, 0, 100, 100]).model_copy(update={"glyphs": Glyphs.DRAWN, "glyphs_edited": True})
    out = merge_detection(doc(set_by_hand), [det_region((0, 0, 100, 100))], INFO)
    assert [(r.id, r.glyphs) for r in out.regions] == [("drawn", Glyphs.DRAWN)]
