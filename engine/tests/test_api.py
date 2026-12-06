from fastapi.testclient import TestClient

from kutoon_engine import API_VERSION, __version__
from kutoon_engine.api.app import EngineState, create_app
from kutoon_engine.schemas import HealthResponse, ModelState

from .conftest import TOKEN


def test_missing_token_is_401(client: TestClient) -> None:
    res = client.get("/health")
    assert res.status_code == 401
    assert res.headers["www-authenticate"] == "Bearer"
    assert res.json() == {
        "error": {"code": "unauthorized", "message": "Missing or invalid bearer token", "retryable": False}
    }


def test_wrong_token_is_401(client: TestClient) -> None:
    assert client.get("/health", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/health", headers={"Authorization": TOKEN}).status_code == 401  # scheme required


def test_unknown_route_still_requires_token(client: TestClient, auth: dict[str, str]) -> None:
    assert client.get("/does-not-exist").status_code == 401
    res = client.get("/does-not-exist", headers=auth)
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "notFound"


def test_foreign_host_is_rejected(auth: dict[str, str]) -> None:
    evil = TestClient(create_app(TOKEN), base_url="http://evil.example")
    res = evil.get("/health", headers=auth)
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "forbiddenHost"


def test_localhost_with_port_is_allowed(auth: dict[str, str]) -> None:
    local = TestClient(create_app(TOKEN), base_url="http://localhost:53817")
    assert local.get("/health", headers=auth).status_code == 200


def test_health_payload(client: TestClient, auth: dict[str, str]) -> None:
    res = client.get("/health", headers=auth)
    assert res.status_code == 200
    body = res.json()
    HealthResponse.model_validate(body)
    assert body["status"] == "ready"
    assert body["version"] == __version__
    assert body["apiVersion"] == API_VERSION
    assert body["models"] == [  # lazy, non-resident: loaded on first use
        {"name": "ctbd-rtdetr-v2", "device": "cpu", "state": "unloaded"},
        {"name": "apple-vision", "device": "ane", "state": "unloaded"},
    ]
    assert body["memory"]["rssBytes"] > 0
    assert "uptimeSeconds" in body and "uptime_seconds" not in body


def test_health_reports_starting_until_resident_models_are_ready(auth: dict[str, str]) -> None:
    state = EngineState()
    state.models.register("hy-mt2-7b-8bit", "mlx", resident=True)
    state.models.register("lama-large-512", "mps", resident=False)
    client = TestClient(create_app(TOKEN, state), base_url="http://127.0.0.1")

    state.models.set_state("hy-mt2-7b-8bit", ModelState.WARMING_UP)
    assert client.get("/health", headers=auth).json()["status"] == "starting"

    state.models.set_state("hy-mt2-7b-8bit", ModelState.READY)
    body = client.get("/health", headers=auth).json()
    assert body["status"] == "ready"  # non-resident LaMa being unloaded does not block readiness
    states = {m["name"]: m["state"] for m in body["models"]}
    assert states["hy-mt2-7b-8bit"] == "ready"
    assert states["lama-large-512"] == "unloaded"
