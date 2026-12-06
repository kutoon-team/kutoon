import pytest
from fastapi.testclient import TestClient

from kutoon_engine.api.app import create_app

TOKEN = "test-token-0123456789"


@pytest.fixture
def client() -> TestClient:
    # TestClient sends Host "testserver"; use a loopback base URL so the Host check passes.
    return TestClient(create_app(TOKEN), base_url="http://127.0.0.1")


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _no_generative_eraser(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never load the 4 GB generative model; the ones about it inject a fake."""
    monkeypatch.setenv("COMIC_CLEAN_GENERATIVE", "0")
    monkeypatch.setenv("COMIC_TEXT_SEGMENT", "0")
    monkeypatch.delenv("COMIC_GEMINI_API_KEY", raising=False)  # never call Gemini; tests inject a fake
