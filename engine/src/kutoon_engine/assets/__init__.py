"""Pinned model assets: lockfile, local store and verified downloads.

    uv run python -m kutoon_engine.assets list
    uv run python -m kutoon_engine.assets fetch ctbd-rtdetr-v2

Every file is pinned by URL (at a fixed commit) and SHA-256 in `models.lock.json`.
A file is only ever used after its hash has been verified.
"""

from kutoon_engine.assets.store import AssetError, ModelStore, models_dir

__all__ = ["AssetError", "ModelStore", "models_dir"]
