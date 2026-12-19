"""Fonts: what is installed, what the lettering still needs, importing and removing files.

The app neither ships nor downloads fonts (user's decision, 2026-12-19): the user imports the files
they obtained; they are copied into the app's font folder, which the Mac app reads too.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import skia
from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from kutoon_engine.schemas import (
    ArtStyleInfo,
    ErrorCode,
    FontImportRequest,
    FontInfo,
    FontNeed,
    FontRemoveRequest,
    FontsState,
)
from kutoon_engine.sfx.dictionary import app_support_dir
from kutoon_engine.typeset.fonts import FONT_SUFFIXES, FONTS, user_font_dirs
from kutoon_engine.typeset.lettering import DIALOGUE_FONT, SFX_FONT, SFX_SOFT_FONT
from kutoon_engine.typeset.sfx import ART_STYLES

#: Open fonts of the art styles and their official pages (shown, never fetched).
OPEN_FONTS = {
    "Yozai-Medium": ("悠哉字体", "SIL OFL 1.1", "https://github.com/lxgw/yozai-font/releases"),
    "Xiaolai": ("小赖字体", "SIL OFL 1.1", "https://github.com/lxgw/kose-font/releases"),
    "LongCang-Regular": ("龙藏体", "SIL OFL 1.1", "https://fonts.google.com/specimen/Long+Cang"),
    "ZhiMangXing-Regular": ("志莽行书", "SIL OFL 1.1", "https://fonts.google.com/specimen/Zhi+Mang+Xing"),
    "MaShanZheng-Regular": ("马善政楷书", "SIL OFL 1.1", "https://fonts.google.com/specimen/Ma+Shan+Zheng"),
    "LiuJianMaoCao-Regular": ("流江毛草", "SIL OFL 1.1", "https://fonts.google.com/specimen/Liu+Jian+Mao+Cao"),
}


def font_folder() -> Path:
    return app_support_dir() / "Fonts"


def hint(font: str) -> str:
    if font in OPEN_FONTS:
        title, license_, page = OPEN_FONTS[font]
        return f"{title}（{license_}）：{page}"
    if font == "ChillZhuo":
        return "寒蝉手拙体：请自行获取字体文件"
    return "系统字体：macOS 可在「字体册」里下载；Windows 请安装同名字体或在排字里换一款"


def _imported_files() -> dict[str, Path]:
    """PostScript name → the imported file holding it."""
    found: dict[str, Path] = {}
    for folder in user_font_dirs():
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() not in FONT_SUFFIXES:
                continue
            for index in range(8):
                face = skia.Typeface.MakeFromFile(str(path), index)
                if face is None:
                    break
                found.setdefault(face.getPostScriptName(), path)
    return found


def fonts_state() -> FontsState:
    imported = _imported_files()
    fonts = [
        FontInfo(
            name=name,
            family=face.getFamilyName(),
            imported=name in imported,
            title=_title(face),
            chinese=_chinese(face),
        )
        for name, face in sorted(FONTS.faces().items())
    ]
    needs = [
        FontNeed(
            font=DIALOGUE_FONT,
            title="苹方",
            used_by="对白（默认）",
            installed=FONTS.is_installed(DIALOGUE_FONT),
            hint=hint(DIALOGUE_FONT),
        ),
        FontNeed(
            font=SFX_FONT,
            title="楷体 特粗",
            used_by="动作拟声词（默认）",
            installed=FONTS.is_installed(SFX_FONT),
            hint=hint(SFX_FONT),
        ),
        FontNeed(
            font=SFX_SOFT_FONT,
            title="翩翩体",
            used_by="轻声拟声词（默认）",
            installed=FONTS.is_installed(SFX_SOFT_FONT),
            hint=hint(SFX_SOFT_FONT),
        ),
    ]
    for style in ART_STYLES.values():
        title = OPEN_FONTS.get(style.font, (style.title,))[0]
        needs.append(
            FontNeed(
                font=style.font,
                title=title,
                used_by=f"艺术字「{style.title}」",
                installed=FONTS.is_installed(style.font),
                hint=hint(style.font),
            )
        )
    arts = [
        ArtStyleInfo(id=s.id, title=s.title, font=s.font, installed=FONTS.is_installed(s.font))
        for s in ART_STYLES.values()
    ]
    return FontsState(fonts=fonts, needs=needs, arts=arts)


def _chinese(face) -> bool:
    """Whether a face can letter Chinese: 中文 plus simplified-only 这们说 (Korean and Japanese
    fonts have some Chinese characters, not these)."""
    try:
        return all(g != 0 for g in face.unicharsToGlyphs([0x4E2D, 0x6587, 0x8FD9, 0x4EEC, 0x8BF4]))
    except Exception:
        return False


def _title(face) -> str:
    """The family name in Chinese when the font has one (苹方-简 rather than PingFang SC)."""
    try:
        names = face.getFamilyNames()
    except Exception:
        return face.getFamilyName()
    for want in ("zh-Hans", "zh-CN", "zh-Hant", "zh-TW", "zh-HK", "zh"):
        for name, language in names:  # (string, BCP-47 language)
            if str(language).startswith(want) and str(name).strip():
                return str(name)
    return face.getFamilyName()


def import_fonts(paths: list[str]) -> list[str]:
    """Copies font files into the app's folder; returns the PostScript names they hold."""
    folder = font_folder()
    folder.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    for raw in paths:
        source = Path(raw)
        if source.suffix.lower() not in FONT_SUFFIXES or not source.is_file():
            raise ValueError(f"不是字体文件：{source.name}")
        face = skia.Typeface.MakeFromFile(str(source), 0)
        if face is None:
            raise ValueError(f"无法读取字体：{source.name}")
        target = folder / source.name
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)  # content only: system and read-only files carry flags
        names.append(face.getPostScriptName())
    FONTS.refresh()
    return names


def remove_font(name: str) -> bool:
    path = _imported_files().get(name)
    if path is None:
        return False
    path.unlink()
    FONTS.refresh()
    return True


def font_router(api_error) -> APIRouter:
    router = APIRouter()

    @router.get("/fonts", response_model=FontsState, response_model_by_alias=True)
    async def list_fonts() -> FontsState:
        return await run_in_threadpool(fonts_state)

    @router.post("/fonts/import", response_model=FontsState, response_model_by_alias=True)
    async def import_(body: FontImportRequest) -> FontsState:
        try:
            await run_in_threadpool(import_fonts, body.paths)
        except ValueError as exc:
            raise api_error(422, ErrorCode.INVALID_REQUEST, str(exc)) from None
        return await run_in_threadpool(fonts_state)

    @router.post("/fonts/remove", response_model=FontsState, response_model_by_alias=True)
    async def remove(body: FontRemoveRequest) -> FontsState:
        if not await run_in_threadpool(remove_font, body.name):
            raise api_error(404, ErrorCode.NOT_FOUND, f"没有导入过这款字体：{body.name}")
        return await run_in_threadpool(fonts_state)

    return router
