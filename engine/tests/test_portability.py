"""Code that runs on macOS and Windows alike: UTF-8 text IO, no Unix-only modules at import time."""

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
    assert not offenders, 'add encoding="utf-8": ' + ", ".join(offenders)


#: Unix-only modules: importing them at module level breaks the engine on Windows.
_UNIX_ONLY = {"resource", "fcntl", "termios", "pwd", "grp"}


def test_no_unix_only_imports_at_module_level() -> None:
    offenders = []
    for path in (ROOTS[0]).rglob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            offenders += [f"{path.name}:{node.lineno} {n}" for n in names if n.split(".")[0] in _UNIX_ONLY]
    assert not offenders, "import these inside a platform check: " + ", ".join(offenders)


def test_parent_probe_does_not_signal_the_process() -> None:
    import os
    import subprocess
    import sys

    from kutoon_engine.runtime.watchdog import _pid_alive

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert _pid_alive(child.pid)
        assert child.poll() is None  # still running: probing must not terminate it (os.kill does on Windows)
    finally:
        child.kill()
        child.wait()
    pid = child.pid
    # Windows keeps a process "existing" while a handle to it is open: Popen's goes with the object.
    del child
    import gc

    gc.collect()
    assert not _pid_alive(pid)
    assert _pid_alive(os.getpid())
