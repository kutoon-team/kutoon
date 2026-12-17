from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from kutoon_engine.strip import StripError, StripReader, build_layout, natural_key
from kutoon_engine.strip.preview import render_overview

RED, GREEN, BLUE, GRAY = (255, 0, 0), (0, 255, 0), (0, 0, 255), (128, 128, 128)


def _save(path: Path, size: tuple[int, int], color: tuple[int, int, int], fmt: str | None = None) -> None:
    Image.new("RGB", size, color).save(path, format=fmt)


@pytest.fixture
def chapter(tmp_path: Path) -> Path:
    """Three 100-px-wide slices in mixed formats, named so plain sorting gets the order wrong."""
    _save(tmp_path / "ep1_2.jpg", (100, 50), GREEN)
    _save(tmp_path / "ep1_10.webp", (100, 30), BLUE, "WEBP")
    _save(tmp_path / "ep1_1.png", (100, 40), RED)
    (tmp_path / ".hidden.png").write_bytes(b"ignored")
    (tmp_path / "notes.txt").write_text("not an image", encoding="utf-8")
    return tmp_path


def test_natural_key_orders_numbers_numerically() -> None:
    names = ["10.jpg", "2.jpg", "1.jpg", "ep1_010.png", "ep1_002.png", "B.png", "a.png"]
    assert sorted(names, key=natural_key) == [
        "1.jpg",
        "2.jpg",
        "10.jpg",
        "a.png",
        "B.png",
        "ep1_002.png",
        "ep1_010.png",
    ]


def test_layout_stacks_slices_in_natural_order(chapter: Path) -> None:
    layout = build_layout(chapter)
    assert [s.file for s in layout.slices] == ["ep1_1.png", "ep1_2.jpg", "ep1_10.webp"]
    assert [s.offset_y for s in layout.slices] == [0, 40, 90]
    assert (layout.width, layout.height) == (100, 120)
    assert layout.skipped == []


def test_width_tie_prefers_the_wider_slice(tmp_path: Path) -> None:
    _save(tmp_path / "1.png", (100, 40), RED)
    _save(tmp_path / "2.png", (200, 100), GREEN)
    layout = build_layout(tmp_path)
    assert layout.width == 200  # upscale the odd one rather than throw detail away
    assert layout.slices[0].scale == 2.0


def test_odd_width_slice_is_scaled_to_common_width(tmp_path: Path) -> None:
    _save(tmp_path / "1.png", (100, 40), RED)
    _save(tmp_path / "2.png", (200, 100), GREEN)  # double width -> half scale on the strip
    _save(tmp_path / "3.png", (100, 40), BLUE)
    layout = build_layout(tmp_path)
    assert layout.width == 100
    odd = layout.slices[1]
    assert (odd.scale, odd.strip_height, odd.offset_y) == (0.5, 50, 40)
    assert layout.height == 130


def test_corrupt_image_is_skipped_not_fatal(chapter: Path) -> None:
    (chapter / "ep1_3.jpg").write_bytes(b"\xff\xd8 definitely not a jpeg")
    layout = build_layout(chapter)
    assert layout.skipped == ["ep1_3.jpg"]
    assert len(layout.slices) == 3


def test_single_image_file_is_a_one_slice_strip(chapter: Path) -> None:
    layout = build_layout(chapter / "ep1_2.jpg")
    assert layout.root == str(chapter.resolve())
    assert [s.file for s in layout.slices] == ["ep1_2.jpg"]


@pytest.mark.parametrize(
    ("make", "code"),
    [
        (lambda p: Path("relative/dir"), "invalidRequest"),
        (lambda p: p / "missing", "notFound"),
        (lambda p: p, "noImages"),
    ],
)
def test_bad_paths(tmp_path: Path, make, code: str) -> None:
    with pytest.raises(StripError) as info:
        build_layout(make(tmp_path))
    assert info.value.code == code


def test_crop_spans_slice_boundaries_pixel_exact(chapter: Path) -> None:
    reader = StripReader(build_layout(chapter))
    band = reader.crop(30, 100)  # 10 rows of red, 50 of green, 10 of blue
    assert band.size == (100, 70)
    assert band.getpixel((50, 0)) == RED
    assert band.getpixel((50, 9)) == RED
    assert band.getpixel((50, 10))[1] > 240  # JPEG green, allow compression error
    assert band.getpixel((50, 59))[1] > 240
    assert band.getpixel((50, 60))[2] > 240  # WebP blue
    assert band.getpixel((50, 69))[2] > 240


def test_crop_clamps_to_strip(chapter: Path) -> None:
    reader = StripReader(build_layout(chapter))
    assert reader.crop(-50, 10_000).size == (100, 120)
    with pytest.raises(ValueError):
        reader.crop(200, 300)


def test_crop_of_scaled_slice_has_strip_width(tmp_path: Path) -> None:
    _save(tmp_path / "1.png", (100, 40), RED)
    _save(tmp_path / "2.png", (200, 100), GRAY)
    _save(tmp_path / "3.png", (100, 40), BLUE)  # 100 px is the majority width
    reader = StripReader(build_layout(tmp_path))
    band = reader.crop(30, 90)
    assert band.size == (100, 60)
    assert band.getpixel((99, 59)) == GRAY


def test_coordinate_mapping_and_box_split(tmp_path: Path) -> None:
    _save(tmp_path / "1.png", (100, 40), RED)
    _save(tmp_path / "2.png", (200, 100), GREEN)  # strip rows 40..90 at scale 0.5
    _save(tmp_path / "3.png", (100, 40), BLUE)  # 100 px is the majority width
    reader = StripReader(build_layout(tmp_path))

    assert reader.slice_at(0) == 0
    assert reader.slice_at(39.9) == 0
    assert reader.slice_at(40) == 1
    assert reader.slice_at(89.9) == 1
    assert reader.slice_at(10_000) == 2
    assert reader.to_native(50, 60) == (1, 100.0, 40.0)

    # A bubble straddling the seam splits into one native box per slice.
    pieces = reader.split_box((10, 30, 60, 50))
    assert [(p.slice_index, p.box) for p in pieces] == [(0, (10, 30, 60, 40)), (1, (20, 0, 120, 20))]
    assert reader.split_box((10, 50, 10, 60)) == []


def test_reader_cache_is_bounded(chapter: Path) -> None:
    reader = StripReader(build_layout(chapter), cache_slices=1)
    reader.crop(0, 120)
    assert len(reader._cache) == 1


def test_overview_renders_long_strip_in_columns(tmp_path: Path) -> None:
    for i in range(6):
        _save(tmp_path / f"{i}.png", (800, 4000), (i * 40, 100, 200))
    overview = render_overview(build_layout(tmp_path), column_width=100, column_height=1000)
    # 800 x 24000 strip at 1/8 -> 3000 px tall -> 3 columns of 1000
    assert overview.size == (3 * 100 + 2 * 12, 1000)


def test_layout_endpoint(client: TestClient, auth: dict[str, str], chapter: Path) -> None:
    res = client.post("/strips/layout", json={"path": str(chapter)}, headers=auth)
    assert res.status_code == 200
    body = res.json()
    assert body["height"] == 120
    assert body["slices"][2] == {
        "index": 2,
        "file": "ep1_10.webp",
        "width": 100,
        "height": 30,
        "scale": 1.0,
        "offsetY": 90,
        "stripHeight": 30,
    }


def test_layout_endpoint_errors(client: TestClient, auth: dict[str, str], tmp_path: Path) -> None:
    res = client.post("/strips/layout", json={"path": str(tmp_path / "missing")}, headers=auth)
    assert (res.status_code, res.json()["error"]["code"]) == (404, "notFound")

    res = client.post("/strips/layout", json={"path": str(tmp_path)}, headers=auth)
    assert (res.status_code, res.json()["error"]["code"]) == (422, "noImages")

    res = client.post("/strips/layout", json={}, headers=auth)
    assert (res.status_code, res.json()["error"]["code"]) == (422, "invalidRequest")
