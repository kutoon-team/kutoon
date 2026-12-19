"""Settings → 本机与模型: the model list, importing or linking what the user downloaded, removing it."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.assets.store import ModelStore, load_lock
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry

from .conftest import TOKEN
from .test_polish import _wait


def _client(tmp_path: Path) -> tuple[TestClient, ModelStore]:
    payload = b"weights" * 1000
    source = tmp_path / "src.bin"
    source.write_bytes(payload)
    lock = {
        "version": 1,
        "models": {
            "core-model": {
                "title": "检测",
                "optional": False,
                "description": "core",
                "license": "MIT",
                "source": "x",
                "files": {
                    "a.bin": {
                        "urls": [source.as_uri()],
                        "sha256": hashlib.sha256(payload).hexdigest(),
                        "size": len(payload),
                    }
                },
            },
            "extra": {
                "title": "手写拟声词识别",
                "optional": True,
                "description": "optional",
                "license": "Apache-2.0",
                "source": "x",
                "files": {
                    "w.bin": {
                        "urls": [source.as_uri()],
                        "sha256": hashlib.sha256(payload).hexdigest(),
                        "size": len(payload),
                    }
                },
            },
            "elsewhere": {
                "title": "别的平台",
                "optional": True,
                "platforms": ["no-such-os"],
                "description": "x",
                "license": "MIT",
                "source": "x",
                "files": {"z.bin": {"urls": [source.as_uri()], "sha256": "0" * 64, "size": 1}},
            },
        },
    }
    store = ModelStore(tmp_path / "models", load_lock(json.dumps(lock)))
    models = ModelRegistry()
    service = ChapterService(models, assets=store)
    client = TestClient(create_app(TOKEN, EngineState(models=models, chapters=service)), base_url="http://127.0.0.1")
    return client, store


AUTH = {"Authorization": f"Bearer {TOKEN}"}
PAYLOAD = b"weights" * 1000


def _listed(client: TestClient) -> dict[str, dict]:
    return {m["id"]: m for m in client.get("/models", headers=AUTH).json()["models"]}


def _attach(client: TestClient, body: dict) -> dict:
    job = client.post("/models/attach", json=body, headers=AUTH)
    assert job.status_code == 202 and job.json()["kind"] == "attach"
    return _wait(client, AUTH, job.json()["id"])


def test_models_list_names_the_download_page_and_files(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    listed = _listed(client)
    assert listed["extra"]["optional"] and listed["extra"]["state"] == "none"
    assert listed["extra"]["files"] == [
        {"name": "src.bin", "size": len(PAYLOAD), "url": (tmp_path / "src.bin").as_uri()}
    ]
    assert not listed["core-model"]["optional"]
    assert not listed["elsewhere"]["supported"]
    body = client.get("/models", headers=AUTH).json()
    assert body["folder"] == str(tmp_path / "models")


def test_import_copies_after_checking_sha256(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    download = tmp_path / "Downloads" / "whatever-name.bin"
    download.parent.mkdir()
    download.write_bytes(PAYLOAD)
    assert _attach(client, {"id": "extra", "paths": [str(download)], "mode": "import"})["state"] == "succeeded"
    m = _listed(client)["extra"]
    assert m["state"] == "ready" and m["installed"] and not m["linked"]
    assert (tmp_path / "models" / "extra" / "w.bin").read_bytes() == PAYLOAD
    assert download.exists()  # imported = copied

    after = client.post("/models/remove", json={"id": "extra"}, headers=AUTH).json()
    assert {m["id"]: m for m in after["models"]}["extra"]["state"] == "none"
    assert not (tmp_path / "models" / "extra").exists() and download.exists()


def test_link_uses_the_file_in_place_and_notices_when_it_moves(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    folder = tmp_path / "AI"
    (folder / "nested").mkdir(parents=True)
    (folder / "nested" / "src.bin").write_bytes(PAYLOAD)
    assert _attach(client, {"id": "core-model", "paths": [str(folder)], "mode": "link"})["state"] == "succeeded"
    m = _listed(client)["core-model"]
    assert m["state"] == "ready" and m["linked"] and m["location"] == str((folder / "nested").resolve())
    assert store.require("core-model", "a.bin") == (folder / "nested" / "src.bin").resolve()
    assert not (tmp_path / "models" / "core-model").exists()

    (folder / "nested" / "src.bin").rename(folder / "moved.bin")
    assert _listed(client)["core-model"]["state"] == "missing"
    client.post("/models/remove", json={"id": "core-model"}, headers=AUTH)  # unlink: the file stays
    assert _listed(client)["core-model"]["state"] == "none" and (folder / "moved.bin").exists()


def test_wrong_or_incomplete_files_are_refused_with_a_reason(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    broken = tmp_path / "w.bin"
    broken.write_bytes(PAYLOAD[:-1] + b"X")  # right size, wrong content
    failed = _attach(client, {"id": "extra", "paths": [str(broken)], "mode": "import"})
    assert failed["state"] == "failed" and "内容不对" in failed["error"]["message"]
    other = tmp_path / "other.bin"
    other.write_bytes(b"x" * 10)
    failed = _attach(client, {"id": "extra", "paths": [str(tmp_path / "missing"), str(other)], "mode": "import"})
    assert "缺少文件" in failed["error"]["message"] or "不对" in failed["error"]["message"]
    assert _listed(client)["extra"]["state"] == "none"
    assert client.post("/models/attach", json={"id": "extra", "paths": ["/no/such"]}, headers=AUTH).status_code == 404
    assert (
        client.post("/models/attach", json={"id": "elsewhere", "paths": [str(other)]}, headers=AUTH).status_code == 409
    )
    assert client.post("/models/attach", json={"id": "nope", "paths": [str(other)]}, headers=AUTH).status_code == 404


def test_scan_attaches_every_model_found_in_a_folder(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    folder = tmp_path / "dl"
    folder.mkdir()
    (folder / "src.bin").write_bytes(PAYLOAD)  # both models use this file name and content
    job = client.post("/models/scan", json={"folder": str(folder), "mode": "link"}, headers=AUTH)
    assert job.status_code == 202
    assert _wait(client, AUTH, job.json()["id"])["state"] == "succeeded"
    listed = _listed(client)
    assert listed["core-model"]["state"] == listed["extra"]["state"] == "ready"
    assert client.post("/models/scan", json={"folder": "/no/such"}, headers=AUTH).status_code == 404


def test_llama_runtime_is_imported_from_the_release_archive(tmp_path: Path, monkeypatch) -> None:
    import io
    import tarfile

    from kutoon_engine.runtime import llama

    archive = tmp_path / "llama-test-bin.tar.gz"
    with tarfile.open(archive, "w:gz") as t:
        data = b"#!/bin/sh\necho version: 13435\n"
        info = tarfile.TarInfo(f"build/bin/{llama.exe_name()}")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setattr(llama, "backend", lambda: "test")
    monkeypatch.setitem(llama.LLAMA_ASSETS, "test", [(archive.name, sha)])
    client, store = _client(tmp_path)
    store.specs["extra"] = dataclasses.replace(store.specs["extra"], runtime="llama.cpp")
    runtime = client.get("/models", headers=AUTH).json()["runtime"]
    assert runtime["id"] == "llama.cpp" and runtime["state"] == "none"
    assert runtime["files"][0]["name"] == archive.name and runtime["source"].endswith(llama.LLAMA_BUILD)

    assert _attach(client, {"id": "llama.cpp", "paths": [str(tmp_path)], "mode": "import"})["state"] == "succeeded"
    assert client.get("/models", headers=AUTH).json()["runtime"]["state"] == "ready"
    client.post("/models/remove", json={"id": "llama.cpp"}, headers=AUTH)
    assert client.get("/models", headers=AUTH).json()["runtime"]["state"] == "none"


def test_install_still_downloads_for_the_swift_app(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    job = client.post("/models/install", json={"id": "extra"}, headers=AUTH)
    assert job.status_code == 202 and job.json()["kind"] == "install"
    assert _wait(client, AUTH, job.json()["id"])["state"] == "succeeded"
    assert store.is_installed("extra")
