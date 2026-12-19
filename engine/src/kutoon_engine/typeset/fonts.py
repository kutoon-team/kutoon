"""Fonts by PostScript name, on macOS and Windows alike (M5 P2).

The installed system fonts plus the app's font folder (fonts the user downloaded or imported) are
indexed once; a name that is not installed falls back to a face of the same role on this platform
(PingFang on the Mac, Microsoft YaHei on Windows), never to a font download from a render.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import skia

from kutoon_engine.sfx.dictionary import app_support_dir

#: Fonts Apple ships with macOS that a Windows machine does not have, mapped to a stand-in there.
WINDOWS_STAND_INS = {
    "PingFangSC-Regular": "MicrosoftYaHei",
    "PingFangSC-Semibold": "MicrosoftYaHei-Bold",
    "STKaitiSC-Black": "KaiTi",
    "STKaitiSC-Regular": "KaiTi",
    "HanziPenSC-W5": "KaiTi",
    "WeibeiSC-Bold": "KaiTi",
    "STXingkaiSC-Bold": "KaiTi",
}
FALLBACK = "MicrosoftYaHei" if sys.platform == "win32" else "PingFangSC-Regular"
FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")


def user_font_dirs() -> list[Path]:
    """Where the app keeps downloaded and imported fonts (current and legacy app folders)."""
    base = app_support_dir()
    dirs = [base / "Fonts"]
    legacy = base.parent / "ComicTranslate" / "Fonts"
    if legacy != dirs[0]:
        dirs.append(legacy)
    extra = os.environ.get("KUTOON_FONT_DIR")
    if extra:
        dirs.insert(0, Path(extra))
    return [d for d in dirs if d.is_dir()]


class FontIndex:
    """PostScript name → typeface, built once and refreshed on request (after an import)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._faces: dict[str, skia.Typeface] | None = None
        self._fonts: dict[tuple[str, float], skia.Font] = {}
        self._fallbacks: dict[tuple[str, str], skia.Typeface | None] = {}

    def _build(self) -> dict[str, skia.Typeface]:
        faces: dict[str, skia.Typeface] = {}
        manager = skia.FontMgr()
        for i in range(manager.countFamilies()):
            styles = manager.matchFamily(manager.getFamilyName(i))
            for j in range(styles.count()):
                face = styles.createTypeface(j)
                if face is not None:
                    faces.setdefault(face.getPostScriptName(), face)
        for folder in user_font_dirs():
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() not in FONT_SUFFIXES:
                    continue
                for index in range(8):  # a collection holds several faces
                    face = skia.Typeface.MakeFromFile(str(path), index)
                    if face is None:
                        break
                    faces[face.getPostScriptName()] = face  # the user's file wins
        return faces

    def faces(self) -> dict[str, skia.Typeface]:
        with self._lock:
            if self._faces is None:
                self._faces = self._build()
            return self._faces

    def refresh(self) -> None:
        with self._lock:
            self._faces = None
            self._fonts.clear()
            self._fallbacks.clear()

    def is_installed(self, name: str) -> bool:
        return name in self.faces()

    def typeface(self, name: str) -> skia.Typeface:
        faces = self.faces()
        face = faces.get(name)
        if face is None and sys.platform == "win32":
            face = faces.get(WINDOWS_STAND_INS.get(name, ""))
        return face or faces.get(FALLBACK) or skia.Typeface.MakeDefault()

    def font(self, name: str, size: float) -> skia.Font:
        key = (name, float(size))
        with self._lock:
            hit = self._fonts.get(key)
        if hit is not None:
            return hit
        font = skia.Font(self.typeface(name), float(size))
        font.setSubpixel(True)
        font.setEdging(skia.Font.Edging.kAntiAlias)
        with self._lock:
            if len(self._fonts) > 4000:
                self._fonts.clear()
            self._fonts[key] = font
        return font

    def _fallback(self, name: str, ch: str) -> skia.Typeface | None:
        """A typeface that has `ch` when the font `name` does not (♡ in PingFang, Hangul in a brush face)."""
        key = (name, ch)
        if key in self._fallbacks:
            return self._fallbacks[key]
        face = skia.FontMgr().matchFamilyStyleCharacter("", skia.FontStyle(), ["zh-Hans", "ko", "ja"], ord(ch))
        self._fallbacks[key] = face
        return face

    def runs(self, name: str, size: float, text: str) -> list[tuple[skia.Font, str]]:
        """`text` cut into runs drawn with one font each: the named font, or for the characters it
        lacks, one the system has them in (as CoreText substitutes on the Mac)."""
        primary = self.font(name, size)
        out: list[tuple[skia.Font, str]] = []
        for ch in text:
            font = primary
            if not ch.isspace() and primary.unicharToGlyph(ord(ch)) == 0:
                face = self._fallback(name, ch)
                if face is not None:
                    font = self.font_for(face, size)
            if out and out[-1][0] is font:
                out[-1] = (font, out[-1][1] + ch)
            else:
                out.append((font, ch))
        return out

    def font_for(self, face: skia.Typeface, size: float) -> skia.Font:
        key = ("\0" + face.getPostScriptName(), float(size))
        with self._lock:
            hit = self._fonts.get(key)
            if hit is None:
                hit = skia.Font(face, float(size))
                hit.setSubpixel(True)
                hit.setEdging(skia.Font.Edging.kAntiAlias)
                self._fonts[key] = hit
            return hit

    def measure(self, name: str, size: float, text: str) -> float:
        """Advance width of `text`, missing characters measured in their fallback font."""
        return sum(font.measureText(run) for font, run in self.runs(name, size, text))


FONTS = FontIndex()
