"""Builds the engine runtime the installers carry: a standalone CPython (uv's python-build-standalone)
with the engine and its locked dependencies installed into it, in desktop/src-tauri/engine-runtime/.
`tauri.bundle.json` ships that folder as the app's `engine/` resource; engine.rs starts it.

Run on the platform being built (macOS arm64 or Windows x64), from the repository root:

    uv run --no-project python desktop/scripts/bundle_engine.py

Models and fonts are not bundled: the app downloads them when asked.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "engine"
OUT = ROOT / "desktop" / "src-tauri" / "engine-runtime"
PYTHON = "3.12"
WINDOWS = sys.platform == "win32"


def run(*args: str | Path, cwd: Path | None = None) -> None:
    print("+", " ".join(str(a) for a in args), flush=True)
    subprocess.run([str(a) for a in args], check=True, cwd=cwd)


def output(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def standalone_python() -> Path:
    """The root of a uv-managed (relocatable) CPython install."""
    run("uv", "python", "install", PYTHON)
    exe = Path(output("uv", "python", "find", "--managed-python", PYTHON)).resolve()
    return exe.parent if WINDOWS else exe.parents[1]


def interpreter(root: Path) -> Path:
    return root / "python.exe" if WINDOWS else root / "bin" / "python3"


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    python_root = OUT / "python"
    # Links followed: the installers copy plain files.
    shutil.copytree(standalone_python(), python_root, symlinks=False)
    marker = next(python_root.rglob("EXTERNALLY-MANAGED"), None)
    if marker is not None:
        marker.unlink()  # this copy is ours to install into
    python = interpreter(python_root)

    with tempfile.TemporaryDirectory() as tmp:
        requirements = Path(tmp) / "requirements.txt"
        run(
            "uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes",
            "--format", "requirements-txt", "-o", requirements, cwd=ENGINE,
        )  # fmt: skip
        run("uv", "pip", "install", "--python", python, "-r", requirements)
        run("uv", "pip", "install", "--python", python, "--no-deps", ENGINE)

    strip(python_root)
    # Compiled once here: the installed folder may not be writable (Program Files, a signed .app),
    # and the engine starts with PYTHONDONTWRITEBYTECODE. Unchecked hashes: copying changes mtimes.
    # A few third-party files are not valid Python 3 (never imported): reported, not fatal.
    library = python_root / "Lib" if WINDOWS else python_root / "lib"
    print("+ compileall", library, flush=True)
    compiled = subprocess.run(
        [str(python), "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash", str(library)]
    )
    if compiled.returncode:
        print("compileall: some files could not be compiled (see above)", flush=True)

    if sys.platform == "darwin":
        adhoc_sign(python_root)
    run(python, "-c", "import kutoon_engine, skia, onnxruntime, cv2; print('engine runtime ok')")
    size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"engine runtime: {OUT} ({size / 1e9:.2f} GB)")


def strip(root: Path) -> None:
    """What the engine never uses: Tk/Tcl, IDLE, the standard library's own tests."""
    library = root / "Lib" if WINDOWS else root / "lib" / f"python{PYTHON}"
    for path in [root / "tcl", *root.glob("lib/tcl*"), *root.glob("lib/tk*"), *root.glob("lib/itcl*")]:
        shutil.rmtree(path, ignore_errors=True)
    for name in ("test", "idlelib", "tkinter", "turtledemo", "lib2to3/tests"):
        shutil.rmtree(library / name, ignore_errors=True)
    for path in root.glob("DLLs/_tkinter*"):
        path.unlink()
    for path in root.glob("lib/python*/lib-dynload/_tkinter*"):
        path.unlink()


def adhoc_sign(root: Path) -> None:
    """Apple Silicon runs only signed code: every Mach-O file gets an ad-hoc signature (there is no
    Developer ID for this build; tauri signs the app itself the same way)."""
    machos = []
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as f:
                magic = f.read(4)
            if magic in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf"):
                machos.append(path)
    for i in range(0, len(machos), 200):
        run("codesign", "--force", "--sign", "-", *machos[i : i + 200])
    print(f"ad-hoc signed {len(machos)} files")


if __name__ == "__main__":
    os.environ.setdefault("UV_PYTHON_DOWNLOADS", "automatic")
    main()
