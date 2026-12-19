"""Settings → 可选组件: the model list, installing an optional component, removing it."""

from __future__ import annotations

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


def test_optional_components_can_be_listed_installed_and_removed(tmp_path: Path) -> None:
    client, store = _client(tmp_path)
    auth = {"Authorization": f"Bearer {TOKEN}"}
    listed = {m["id"]: m for m in client.get("/models", headers=auth).json()["models"]}
    assert listed["extra"]["optional"] and not listed["extra"]["installed"]
    assert not listed["core-model"]["optional"]
    assert not listed["elsewhere"]["supported"]

    job = client.post("/models/install", json={"id": "extra"}, headers=auth)
    assert job.status_code == 202 and job.json()["kind"] == "install"
    assert _wait(client, auth, job.json()["id"])["state"] == "succeeded"
    assert store.is_installed("extra")

    assert client.post("/models/remove", json={"id": "core-model"}, headers=auth).status_code == 409
    assert client.post("/models/install", json={"id": "elsewhere"}, headers=auth).status_code == 409
    assert client.post("/models/install", json={"id": "nope"}, headers=auth).status_code == 404
    after = client.post("/models/remove", json={"id": "extra"}, headers=auth).json()
    assert not {m["id"]: m for m in after["models"]}["extra"]["installed"]
