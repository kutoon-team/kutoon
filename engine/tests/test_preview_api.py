"""The editor's images (M5 P3): a slice's original or clean file, and its translated preview."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import CleanInfo, RegionKind, RegionOrigin, ReviewRegion

from .conftest import TOKEN

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _chapter(tmp_path: Path, cleaned: bool) -> tuple[TestClient, Path]:
    raw = tmp_path / "作品" / "1화"
    (raw / ".comic_translate" / "clean").mkdir(parents=True)
    for name, shade in (("1.png", 255), ("2.png", 250)):
        Image.new("RGB", (400, 600), (shade,) * 3).save(raw / name)
        if cleaned:
            Image.new("RGB", (400, 600), "white").save(raw / ".comic_translate" / "clean" / name)
    models = ModelRegistry()
    service = ChapterService(models)
    layout = service.layout(str(raw))
    bubble = ReviewRegion(
        id="a",
        kind=RegionKind.BUBBLE,
        origin=RegionOrigin.AUTO,
        bubble_box=[60, 100, 340, 300],
        text_box=[100, 150, 300, 250],
        score=0.9,
        translation="你好，世界！",
    )

    def change(doc):
        doc.regions = [bubble]
        if cleaned:
            doc.clean = CleanInfo(ran_at=datetime.now(UTC), solid=1, inpainted=0, folder=".comic_translate/clean")
        return doc

    service.store.update(layout, change)
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    return client, raw


def test_slice_images_are_served_from_the_chapter_only(tmp_path: Path) -> None:
    client, raw = _chapter(tmp_path, cleaned=True)
    original = client.get("/chapters/image", params={"path": str(raw), "index": 1}, headers=AUTH)
    assert original.status_code == 200 and original.headers["cache-control"] == "no-cache"
    assert np.asarray(Image.open(io.BytesIO(original.content)))[0, 0, 0] == 250
    clean = client.get("/chapters/image", params={"path": str(raw), "index": 1, "kind": "clean"}, headers=AUTH)
    assert np.asarray(Image.open(io.BytesIO(clean.content)))[0, 0, 0] == 255
    assert client.get("/chapters/image", params={"path": str(raw), "index": 9}, headers=AUTH).status_code == 404
    bad = client.get("/chapters/image", params={"path": str(raw), "index": 0, "kind": "../x"}, headers=AUTH)
    assert bad.status_code == 422


def test_render_letters_the_saved_or_the_given_regions(tmp_path: Path) -> None:
    client, raw = _chapter(tmp_path, cleaned=True)
    saved = client.post("/chapters/render", json={"path": str(raw), "index": 0}, headers=AUTH)
    assert saved.status_code == 200 and saved.headers["content-type"] == "image/jpeg"
    page = np.asarray(Image.open(io.BytesIO(saved.content)).convert("L"))
    assert page.shape == (600, 400) and (page[100:300] < 100).sum() > 200  # the translation is drawn

    unsaved = client.post("/chapters/render", json={"path": str(raw), "index": 0, "regions": []}, headers=AUTH)
    assert (np.asarray(Image.open(io.BytesIO(unsaved.content)).convert("L")) < 100).sum() == 0

    band = client.post("/chapters/render", json={"path": str(raw), "index": 0, "rows": [100, 300]}, headers=AUTH)
    assert np.asarray(Image.open(io.BytesIO(band.content))).shape[:2] == (200, 400)


def test_before_any_erasing_the_translation_is_previewed_on_the_original(tmp_path: Path) -> None:
    # Translating and lettering by hand need no 去字 first (AI is optional at every step).
    client, raw = _chapter(tmp_path, cleaned=False)
    page = client.post("/chapters/render", json={"path": str(raw), "index": 1}, headers=AUTH)
    assert page.status_code == 200
    assert abs(int(np.asarray(Image.open(io.BytesIO(page.content)).convert("L"))[5, 5]) - 250) <= 2  # the original
    clean = client.get("/chapters/image", params={"path": str(raw), "index": 0, "kind": "clean"}, headers=AUTH)
    assert clean.status_code == 404


def test_erasing_by_hand_starts_from_copies_of_the_originals(tmp_path: Path) -> None:
    raw = tmp_path / "作品" / "1화"
    raw.mkdir(parents=True)
    Image.new("RGB", (40, 60), (250, 250, 250)).save(raw / "1.jpg")
    service = ChapterService(ModelRegistry())
    layout = service.layout(str(raw))
    folder = service._clean_folder(layout)
    assert (folder / "1.png").is_file()
    assert np.asarray(Image.open(folder / "1.png"))[0, 0, 0] == 250
    assert service.store.load(layout).clean is not None  # the chapter now has clean images to touch up
    assert service._clean_folder(layout) == folder


def test_lettering_tells_where_each_text_is_drawn(tmp_path: Path) -> None:
    client, raw = _chapter(tmp_path, cleaned=True)
    items = client.post("/chapters/lettering", json={"path": str(raw), "index": 0}, headers=AUTH).json()["items"]
    assert [i["id"] for i in items] == ["a"]
    box = items[0]
    assert 60 < box["centerX"] < 340 and 100 < box["centerY"] < 300
    assert box["width"] > box["fontSize"] and "".join(box["lines"]) == "你好，世界！"
    assert box["rotation"] == 0
    assert box["color"].startswith("#") and box["font"] and 0 < box["opacity"] <= 1 and box["lineSpacing"] > 1
    moved = client.post(
        "/chapters/lettering",
        json={
            "path": str(raw),
            "index": 0,
            "regions": [
                {
                    "id": "a",
                    "kind": "bubble",
                    "origin": "auto",
                    "bubbleBox": [60, 100, 340, 300],
                    "textBox": [100, 150, 300, 250],
                    "score": 0.9,
                    "translation": "你好，世界！",
                    "typeset": {"offsetX": 20, "rotation": 10},
                }
            ],
        },
        headers=AUTH,
    ).json()["items"][0]
    assert abs(moved["centerX"] - box["centerX"] - 20) < 0.01 and moved["rotation"] == 10
    assert client.post("/chapters/lettering", json={"path": str(raw), "index": 5}, headers=AUTH).status_code == 404
