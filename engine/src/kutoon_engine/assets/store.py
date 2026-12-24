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
#: The id llama.cpp has in the model list and in links.json.
RUNTIME_ID = "llama.cpp"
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

    @property
    def upstream_name(self) -> str:
        """The file's name on the download page (the local name can differ: lama_fp32.onnx → lama.onnx)."""
        return self.urls[0].split("?")[0].rsplit("/", 1)[-1] if self.urls else Path(self.name).name

    @property
    def names(self) -> set[str]:
        return {Path(self.name).name, self.upstream_name}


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


def _sha256(path: Path, progress: Callable[[int], None] | None = None) -> str:
    digest = hashlib.sha256()
    done = 0
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
            done += len(chunk)
            if progress and done % (64 * _CHUNK) < _CHUNK:
                progress(done)
    if progress:
        progress(done)
    return digest.hexdigest()


LINKS_FILE = "links.json"
#: Folders walked when looking for model files in what the user picked (a download folder can be big).
_MAX_DEPTH = 6


def file_index(sources: list[Path]) -> dict[str, list[Path]]:
    """File name → paths, for the files and folders the user picked (folders walked a few levels)."""
    index: dict[str, list[Path]] = {}

    def walk(folder: Path, depth: int) -> None:
        try:
            entries = list(folder.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                if depth < _MAX_DEPTH:
                    walk(entry, depth + 1)
            elif entry.is_file():
                index.setdefault(entry.name, []).append(entry)

    for src in sources:
        if src.is_dir():
            walk(src, 0)
        elif src.is_file():
            index.setdefault(src.name, []).append(src)
    return index


class ModelStore:
    """Layout: `<models_dir>/<model>/<file>` for imported files; `links.json` maps linked files.

    The app never downloads a model: the user downloads it from the page we name, then imports it
    (copied into the models folder) or links it (used where it is). Either way its sha256 is checked
    once, against models.lock, before it is used.
    """

    def __init__(self, root: Path | None = None, specs: dict[str, ModelSpec] | None = None) -> None:
        self.root = root or models_dir()
        self.specs = specs if specs is not None else load_lock()

    def spec(self, model: str) -> ModelSpec:
        try:
            return self.specs[model]
        except KeyError:
            raise AssetError(f"unknown model {model!r}; known: {', '.join(sorted(self.specs))}") from None

    def path(self, model: str, file: str) -> Path:
        linked = self.links().get(model, {}).get(file)
        return Path(linked) if linked else self.root / model / file

    # -- links -------------------------------------------------------------------------------------

    def links(self) -> dict[str, dict[str, str]]:
        try:
            raw = json.loads((self.root / LINKS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: dict(v) for k, v in raw.items() if isinstance(v, dict)}

    def _save_links(self, links: dict[str, dict[str, str]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / (LINKS_FILE + ".tmp")
        tmp.write_text(json.dumps(links, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.root / LINKS_FILE)

    def state(self, model: str) -> str:
        """ "ready" (every file there), "missing" (a linked file was moved or deleted), or "none"."""
        spec = self.spec(model)
        if all((p := self.path(model, f.name)).is_file() and p.stat().st_size == f.size for f in spec.files):
            return "ready"
        return "missing" if self.links().get(model) else "none"

    def is_linked(self, model: str) -> bool:
        return bool(self.links().get(model))

    def location(self, model: str) -> Path | None:
        """Where the model's files are: the linked file's folder, or its folder in the models folder."""
        linked = self.links().get(model)
        if linked:
            return Path(next(iter(linked.values()))).parent
        folder = self.root / model
        return folder if folder.is_dir() else None

    def owner_of(self, size: int, sha: str | None = None) -> tuple[ModelSpec, FileSpec] | None:
        """The model a file belongs to, judged by size (and sha256 when given)."""
        for spec in self.specs.values():
            for f in spec.files:
                if f.size == size and (sha is None or f.sha256 == sha):
                    return spec, f
        return None

    def attach(
        self,
        model: str,
        sources: list[Path],
        mode: str,
        progress: Progress | None = None,
        index: dict[str, list[Path]] | None = None,
    ) -> None:
        """Imports (copies) or links the model's files found in `sources`, after checking each sha256.

        Raises AssetError with a message for the user (Chinese) naming what is missing or wrong.
        """
        spec = self.spec(model)
        index = index if index is not None else file_index(sources)
        picked = [p for p in sources if p.is_file()]
        found: dict[str, Path] = {}
        wrong: list[str] = []
        for f in spec.files:
            candidates = [p for name in f.names for p in index.get(name, [])]
            for folder in (s for s in sources if s.is_dir()):
                direct = folder / f.name
                if direct.is_file():
                    candidates.insert(0, direct)
            if not candidates and len(spec.files) == 1 and len(picked) == 1:
                candidates = picked  # one file asked, one picked: the name does not matter
            sized = [p for p in candidates if p.stat().st_size == f.size]
            if sized:
                found[f.name] = sized[0]
            else:
                if candidates:
                    owner = self.owner_of(candidates[0].stat().st_size)
                    if owner is not None and owner[0].name != model:
                        raise AssetError(
                            f"选的是「{owner[0].title}」的文件（{owner[1].upstream_name}），不是「{spec.title}」"
                        )
                wrong.append(f.upstream_name if "/" not in f.name else f.name)
        if wrong:
            raise AssetError(f"「{spec.title}」缺少文件：{'、'.join(wrong)}。请从 {spec.source} 下载")

        total = sum(f.size for f in spec.files)
        done = 0
        for f in spec.files:
            src = found[f.name]
            base = done
            actual = _sha256(src, lambda n, b=base: progress(b + n, total) if progress else None)
            if actual != f.sha256:
                owner = self.owner_of(f.size, actual)
                if owner is not None and owner[0].name != model:
                    raise AssetError(f"选的是「{owner[0].title}」的文件，不是「{spec.title}」")
                raise AssetError(f"{src.name} 内容不对（下载不完整或版本不同），请重新从 {spec.source} 下载")
            done += f.size

        links = self.links()
        if mode == "link":
            links[model] = {f.name: str(found[f.name].resolve()) for f in spec.files}
            self._save_links(links)
            return
        for f in spec.files:
            final = self.root / model / f.name
            src = found[f.name]
            if final.exists() and final.resolve() == src.resolve():
                continue
            final.parent.mkdir(parents=True, exist_ok=True)
            part = final.with_name(final.name + ".part")
            shutil.copyfile(src, part)
            part.replace(final)
        if links.pop(model, None) is not None:
            self._save_links(links)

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
        """The program a model runs in (llama-server), imported or linked."""
        if runtime != "llama.cpp":
            raise AssetError(f"unknown runtime {runtime!r}")
        from kutoon_engine.runtime import llama

        linked = self.links().get(RUNTIME_ID, {}).get("llama-server")
        if linked:
            return Path(linked) if Path(linked).is_file() else None
        return llama.installed(self.llama_dir)

    def runtime_state(self) -> str:
        if self.runtime_path("llama.cpp") is not None:
            return "ready"
        return "missing" if self.links().get(RUNTIME_ID) else "none"

    def attach_runtime(self, sources: list[Path], mode: str, progress: Progress | None = None) -> None:
        """llama.cpp from the release archive(s) the user downloaded, or an unpacked folder (linked)."""
        from kutoon_engine.runtime import llama

        which = llama.backend()
        wanted = dict(llama.LLAMA_ASSETS[which])
        index = file_index(sources)
        archives = [p for name in wanted for p in index.get(name, [])]
        exe = next((p for p in index.get(llama.exe_name(), [])), None)
        if archives:
            for archive in archives:
                if (
                    _sha256(archive, lambda n, a=archive: progress(n, a.stat().st_size) if progress else None)
                    != wanted[archive.name]
                ):
                    raise AssetError(f"{archive.name} 内容不对（下载不完整），请重新下载")
                llama.unpack(archive, self.llama_dir, which)
            links = self.links()
            if links.pop(RUNTIME_ID, None) is not None:
                self._save_links(links)
            if llama.installed(self.llama_dir, which) is None:
                raise AssetError(f"还缺 {llama.LLAMA_ASSETS[which][0][0]}")
            missing = [
                name for name, _ in llama.LLAMA_ASSETS[which][1:] if not llama.has_part(self.llama_dir, which, name)
            ]
            if missing:
                raise AssetError(f"还缺 {'、'.join(missing)}（CUDA 运行库，和 llama.cpp 放在同一个下载页）")
            return
        if exe is None:
            raise AssetError(f"没找到 llama.cpp：请选下载的 {next(iter(wanted))}，或解压后的文件夹")
        build = llama.version(exe)
        if build != llama.LLAMA_BUILD:
            raise AssetError(f"这是 llama.cpp {build or '未知版本'}，需要 {llama.LLAMA_BUILD}")
        if mode != "link":
            raise AssetError("解压后的文件夹只能关联；要导入请选下载的压缩包")
        links = self.links()
        links[RUNTIME_ID] = {"llama-server": str(exe.resolve())}
        self._save_links(links)

    def remove_runtime(self) -> None:
        links = self.links()
        if links.pop(RUNTIME_ID, None) is not None:
            self._save_links(links)
        elif self.llama_dir.is_dir():
            shutil.rmtree(self.llama_dir)

    def require(self, model: str, file: str) -> Path:
        """Path of an installed file, or a clear error telling how to fetch it."""
        if not self.is_installed(model):
            spec = self.spec(model)
            # Read by the user (the job's error): what is missing and where to prepare it.
            raise AssetError(
                f"还没有准备「{spec.title or spec.name}」模型："
                "请在「设置 → 本机与模型」下载并导入（或关联已下载的文件）"
            )
        return self.path(model, file)

    def remove(self, model: str) -> None:
        """Forgets a linked model (its files stay where they are) or deletes an imported one's folder."""
        links = self.links()
        if links.pop(self.spec(model).name, None) is not None:
            self._save_links(links)
            return
        folder = self.root / self.spec(model).name
        if folder.is_dir():
            shutil.rmtree(folder)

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
