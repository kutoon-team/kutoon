from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from kutoon_engine.assets.store import AssetError, ModelStore, load_lock

PAYLOAD = b"pretend this is an onnx model" * 1000


def _lock(source: Path, sha: str) -> str:
    return json.dumps(
        {
            "version": 1,
            "models": {
                "toy": {
                    "description": "toy",
                    "license": "MIT",
                    "source": "test",
                    "files": {"model.onnx": {"urls": [source.as_uri()], "sha256": sha, "size": len(PAYLOAD)}},
                }
            },
        }
    )


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "upstream.bin"
    path.write_bytes(PAYLOAD)
    return path


def test_bundled_lock_pins_every_file() -> None:
    specs = load_lock()
    assert "ctbd-rtdetr-v2" in specs
    for spec in specs.values():
        assert spec.license
        for f in spec.files:
            assert len(f.sha256) == 64 and f.size > 0
            assert all("/resolve/" in u and "/main/" not in u for u in f.urls), "URLs must pin a commit"


def test_fetch_verifies_and_installs(tmp_path: Path, source: Path) -> None:
    store = ModelStore(tmp_path / "models", load_lock(_lock(source, hashlib.sha256(PAYLOAD).hexdigest())))
    assert not store.is_installed("toy")
    with pytest.raises(AssetError, match="not installed"):
        store.require("toy", "model.onnx")

    store.fetch("toy")
    assert store.require("toy", "model.onnx").read_bytes() == PAYLOAD
    assert not (tmp_path / "models" / "toy" / "model.onnx.part").exists()


def test_hash_mismatch_is_rejected_and_part_removed(tmp_path: Path, source: Path) -> None:
    store = ModelStore(tmp_path / "models", load_lock(_lock(source, "0" * 64)))
    with pytest.raises(AssetError, match="sha256 mismatch"):
        store.fetch("toy")
    assert not store.is_installed("toy")
    assert not (tmp_path / "models" / "toy" / "model.onnx.part").exists()


def test_unknown_model(tmp_path: Path) -> None:
    with pytest.raises(AssetError, match="unknown model"):
        ModelStore(tmp_path, {}).fetch("nope")
