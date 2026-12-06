from __future__ import annotations

import pytest

from kutoon_engine.llm import deepseek_client
from kutoon_engine.translate.draft import mlx_client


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


def test_local_draft_model_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMIC_MLX_HOST", "127.0.0.1:9000")
    monkeypatch.setenv("COMIC_MLX_MODEL", "Hy-MT2-7B-4bit")
    client = mlx_client()
    assert client.base == "http://127.0.0.1:9000/v1" and client.model == "Hy-MT2-7B-4bit"
