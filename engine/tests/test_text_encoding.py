"""Text files are read and written as UTF-8 everywhere: Windows' default code page breaks Chinese."""

from __future__ import annotations

import ast
from pathlib import Path

ROOTS = [Path(__file__).resolve().parents[1] / "src", Path(__file__).resolve().parent]


def _unspecified(call: ast.Call) -> bool:
    if any(k.arg == "encoding" for k in call.keywords):
        return False
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr in ("read_text", "write_text"):
        return True
    if isinstance(func, ast.Name) and func.id == "open":
        mode = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "mode"), None)
        return mode is None or (isinstance(mode, ast.Constant) and "b" not in str(mode.value))
    return False


def test_text_io_names_its_encoding() -> None:
    offenders = [
        f"{path.name}:{node.lineno}"
        for root in ROOTS
        for path in root.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and _unspecified(node)
    ]
    assert not offenders, "add encoding=\"utf-8\": " + ", ".join(offenders)
