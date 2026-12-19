"""Fonts are imported by the user (the app never downloads them): list, import, remove."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


def _a_font_file() -> Path | None:
    candidates = (
        [Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/consola.ttf")]
        if sys.platform == "win32"
        else [Path("/System/Library/Fonts/Supplemental/Arial.ttf"), Path("/System/Library/Fonts/Helvetica.ttc")]
    )
    return next((p for p in candidates if p.is_file()), None)


def test_import_lists_and_removes_a_font(client, auth, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from kutoon_engine.api import fonts as api
    from kutoon_engine.typeset import fonts

    source = _a_font_file()
    if source is None:
        pytest.skip("no system font file to import")
    folder = tmp_path / "Fonts"
    monkeypatch.setattr(api, "font_folder", lambda: folder)
    monkeypatch.setattr(api, "user_font_dirs", lambda: [folder] if folder.is_dir() else [])
    monkeypatch.setattr(fonts, "user_font_dirs", lambda: [folder] if folder.is_dir() else [])
    fonts.FONTS.refresh()

    state = client.get("/fonts", headers=auth).json()
    assert any(n["usedBy"].startswith("艺术字") for n in state["needs"]) and all(n["hint"] for n in state["needs"])
    imported = client.post("/fonts/import", json={"paths": [str(source)]}, headers=auth)
    assert imported.status_code == 200
    mine = [f for f in imported.json()["fonts"] if f["imported"]]
    assert mine and (folder / source.name).is_file()
    assert client.post("/fonts/import", json={"paths": [str(tmp_path / "x.txt")]}, headers=auth).status_code == 422
    removed = client.post("/fonts/remove", json={"name": mine[0]["name"]}, headers=auth)
    assert removed.status_code == 200 and not (folder / source.name).exists()
    assert client.post("/fonts/remove", json={"name": "Nope-Regular"}, headers=auth).status_code == 404
    fonts.FONTS.refresh()


def test_the_font_list_says_which_fonts_can_letter_chinese_and_lists_art_styles() -> None:
    from kutoon_engine.api.fonts import fonts_state
    from kutoon_engine.typeset.sfx import ART_STYLES

    state = fonts_state()
    assert [a.id for a in state.arts] == list(ART_STYLES)
    assert all(f.title for f in state.fonts)
    korean = [f for f in state.fonts if f.name.startswith("AppleSDGothicNeo")]
    assert not any(f.chinese for f in korean)  # Hangul fonts with a few hanja cannot letter Chinese
