"""Local model store backed by `models.lock.json`."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

log = logging.getLogger(__name__)

MODELS_DIR_ENV = "COMIC_ENGINE_MODELS_DIR"
_CHUNK = 1024 * 1024

Progress = Callable[[int, int], None]  # (bytes done, bytes total)


class AssetError(Exception):
    pass


def _source_checkout() -> Path | None:
    """The repository root when the engine runs from a source checkout (development), else None."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "engine" / "pyproject.toml").is_file() and (parent / "app" / "project.yml").is_file():
            return parent
    return None


def models_dir() -> Path:
    """Where local models live.

    1. `COMIC_ENGINE_MODELS_DIR` if set;
    2. development (running from the repository): `<repo>/models/` (git-ignored), so every model
       the project uses sits next to the code (user decision 2026-11-05);
    3. installed app: `<app support folder>/models/` (`~/Library/Application Support/Kutoon`).
    """
    override = os.environ.get(MODELS_DIR_ENV)
    if override:
        return Path(override).expanduser()
    repo = _source_checkout()
    if repo is not None:
        return repo / "models"
    from kutoon_engine.sfx.dictionary import app_support_dir

    return app_support_dir() / "models"


@dataclass(frozen=True)
class FileSpec:
    name: str
    urls: tuple[str, ...]
    sha256: str
    size: int


@dataclass(frozen=True)
class ModelSpec:
    name: str
    description: str
    license: str
    source: str
    files: tuple[FileSpec, ...]
    title: str = ""
    #: Not needed for the core workflow: installed on request (Settings → 可选组件).
    optional: bool = False
    #: `sys.platform` values it runs on; empty = everywhere.
    platforms: tuple[str, ...] = ()
    #: Program it runs in, installed along with it ("llama.cpp"), or "" for the engine itself.
    runtime: str = ""

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def supported(self) -> bool:
        return not self.platforms or sys.platform in self.platforms


def load_lock(text: str | None = None) -> dict[str, ModelSpec]:
    raw = json.loads(text or resources.files(__package__).joinpath("models.lock.json").read_text(encoding="utf-8"))
    specs: dict[str, ModelSpec] = {}
    for name, entry in raw["models"].items():
        files = tuple(
            FileSpec(name=fname, urls=tuple(f["urls"]), sha256=f["sha256"].lower(), size=int(f["size"]))
            for fname, f in entry["files"].items()
        )
        specs[name] = ModelSpec(
            name=name,
            description=entry["description"],
            license=entry["license"],
            source=entry["source"],
            files=files,
            title=entry.get("title", name),
            optional=bool(entry.get("optional", False)),
            platforms=tuple(entry.get("platforms", ())),
            runtime=entry.get("runtime", ""),
        )
    return specs


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


class ModelStore:
    """Layout: `<models_dir>/<model>/<file>`, with `<file>.part` while downloading."""

    def __init__(self, root: Path | None = None, specs: dict[str, ModelSpec] | None = None) -> None:
        self.root = root or models_dir()
        self.specs = specs if specs is not None else load_lock()

    def spec(self, model: str) -> ModelSpec:
        try:
            return self.specs[model]
        except KeyError:
            raise AssetError(f"unknown model {model!r}; known: {', '.join(sorted(self.specs))}") from None

    def path(self, model: str, file: str) -> Path:
        return self.root / model / file

    def is_installed(self, model: str) -> bool:
        """Cheap check (existence + size). Hashes are verified at download time."""
        spec = self.spec(model)
        if spec.runtime and self.runtime_path(spec.runtime) is None:
            return False
        return all((p := self.path(model, f.name)).is_file() and p.stat().st_size == f.size for f in spec.files)

    @property
    def llama_dir(self) -> Path:
        return self.root / "llama.cpp"

    def runtime_path(self, runtime: str) -> Path | None:
        """The program a model runs in (llama-server), when installed."""
        if runtime != "llama.cpp":
            raise AssetError(f"unknown runtime {runtime!r}")
        from kutoon_engine.runtime import llama

        return llama.installed(self.llama_dir)

    def require(self, model: str, file: str) -> Path:
        """Path of an installed file, or a clear error telling how to fetch it."""
        if not self.is_installed(model):
            raise AssetError(f"model {model!r} is not installed: run `python -m kutoon_engine.assets fetch {model}`")
        return self.path(model, file)

    def remove(self, model: str) -> None:
        """Deletes an installed model's folder (only its own files)."""
        folder = self.root / self.spec(model).name
        if folder.is_dir():
            shutil.rmtree(folder)
        runtime = self.spec(model).runtime
        users = [m for m in self.specs.values() if m.runtime == runtime and (self.root / m.name).is_dir()]
        if runtime == "llama.cpp" and not users and self.llama_dir.is_dir():
            shutil.rmtree(self.llama_dir)  # the last model that ran in it is gone

    def fetch(self, model: str, progress: Progress | None = None) -> None:
        for spec in self.spec(model).files:
            self.fetch_file(model, spec, progress)

    def fetch_file(self, model: str, spec: FileSpec, progress: Progress | None) -> None:
        final = self.path(model, spec.name)
        if final.is_file() and final.stat().st_size == spec.size:
            return
        final.parent.mkdir(parents=True, exist_ok=True)
        part = final.with_name(final.name + ".part")

        errors: list[str] = []
        for url in spec.urls:
            try:
                self._download(url, part, spec.size, progress)
            except (urllib.error.URLError, OSError) as exc:
                errors.append(f"{url}: {exc}")
                log.warning("download failed from %s: %s", url, exc)
                continue
            actual = _sha256(part)
            if actual != spec.sha256:
                part.unlink(missing_ok=True)  # corrupt: never resume from it
                errors.append(f"{url}: sha256 mismatch ({actual})")
                continue
            part.replace(final)
            return
        raise AssetError(f"could not fetch {model}/{spec.name}:\n  " + "\n  ".join(errors))

    @staticmethod
    def _download(url: str, part: Path, size: int, progress: Progress | None) -> None:
        done = part.stat().st_size if part.exists() else 0
        if done > size:
            part.unlink()
            done = 0
        if done == size:
            return
        request = urllib.request.Request(url, headers={"Range": f"bytes={done}-"} if done else {})
        with urllib.request.urlopen(request, timeout=60) as response:
            if done and response.status != 206:  # server ignored Range: start over
                done = 0
            with part.open("ab" if done else "wb") as fh:
                while chunk := response.read(_CHUNK):
                    fh.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, size)
