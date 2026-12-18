from __future__ import annotations

import pytest

from kutoon_engine.llm import deepseek_client
from kutoon_engine.translate.draft import installed_draft_model


def test_deepseek_client_reads_model_and_base_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("COMIC_DEEPSEEK_API_KEY", raising=False)
    assert deepseek_client() is None, "no key: polish and extraction are disabled"
    monkeypatch.setenv("COMIC_DEEPSEEK_API_KEY", "sk-test")
    default = deepseek_client()
    assert default is not None and default.model == "deepseek-chat" and default.base == "https://api.deepseek.com"
    monkeypatch.setenv("COMIC_DEEPSEEK_MODEL", "deepseek-reasoner")
    monkeypatch.setenv("COMIC_DEEPSEEK_BASE", "https://example.com/v1/")
    custom = deepseek_client()
    assert custom is not None and custom.model == "deepseek-reasoner" and custom.base == "https://example.com/v1"


def test_draft_uses_the_best_installed_hy_mt3(tmp_path) -> None:
    import dataclasses

    from kutoon_engine.assets.store import ModelStore, load_lock

    specs = {k: dataclasses.replace(v, platforms=()) for k, v in load_lock().items()}
    store = ModelStore(tmp_path, specs)
    assert installed_draft_model(store) is None
    store.is_installed = lambda name: name == "hy-mt3-7b-q4"  # type: ignore[method-assign]
    assert installed_draft_model(store) == "hy-mt3-7b-q4"
    store.is_installed = lambda name: name in ("hy-mt3-7b-q4", "hy-mt3-7b-q8")  # type: ignore[method-assign]
    assert installed_draft_model(store) == "hy-mt3-7b-q8"
