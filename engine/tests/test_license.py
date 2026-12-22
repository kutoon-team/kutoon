"""Licences (M6): verified offline against our keys, bound to one computer, and what they unlock:
an export without the mark. Activation, refresh and release talk to a stand-in server."""

from __future__ import annotations

import base64
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from PIL import Image

from kutoon_engine import license as lic
from kutoon_engine.license import LicenseError, LicenseStore
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import CleanInfo

KEY = Ed25519PrivateKey.generate()
OTHER = Ed25519PrivateKey.generate()
MACHINE = "a" * 32


def public(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def sign(payload: dict, key: Ed25519PrivateKey = KEY) -> str:
    body = json.dumps({"v": 1, **payload}).encode()
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return json.dumps({"payload": b64(body), "signature": b64(key.sign(body))})


PERSONAL = {
    "license_id": "lic_1",
    "holder": "张三",
    "tier": "personal",
    "features": ["no-watermark"],
    "issued_at": "2026-12-22T00:00:00Z",
    "expires_at": None,
    "max_major": None,
    "machine": MACHINE,
}


@pytest.fixture(autouse=True)
def trusted(monkeypatch):
    monkeypatch.setenv(lic.KEYS_ENV, public(KEY))
    monkeypatch.setattr(lic, "machine_id", lambda: MACHINE)


def store(tmp_path: Path, server: str = "http://127.0.0.1:9") -> LicenseStore:
    return LicenseStore(tmp_path, server)


def test_without_a_licence_exports_carry_the_mark(tmp_path: Path) -> None:
    state = store(tmp_path).state()
    assert (state.status, state.watermark_free, state.machine) == ("none", False, MACHINE)


def test_a_licence_signed_by_us_for_this_computer_unlocks_the_export(tmp_path: Path) -> None:
    s = store(tmp_path)
    state = s.install(sign(PERSONAL))
    assert (state.status, state.watermark_free, state.holder, state.tier) == ("valid", True, "张三", "personal")
    assert s.path.is_file() and s.watermark_free()


def test_what_a_licence_does_not_cover(tmp_path: Path) -> None:
    s = store(tmp_path)
    with pytest.raises(LicenseError, match="签名无效"):
        s.install(sign(PERSONAL, OTHER))  # not our key
    with pytest.raises(LicenseError, match="另一台电脑"):
        s.install(sign({**PERSONAL, "machine": "b" * 32}))
    tampered = json.loads(sign(PERSONAL))
    tampered["payload"] = base64.urlsafe_b64encode(json.dumps({**PERSONAL, "tier": "oem"}).encode()).decode()
    with pytest.raises(LicenseError):
        s.install(json.dumps(tampered))

    yesterday = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    assert s.install(sign({**PERSONAL, "expires_at": yesterday})).status == "expired"
    assert not s.watermark_free(), "an expired subscription brings the mark back"
    assert s.install(sign({**PERSONAL, "max_major": -1})).status == "old_version"
    assert s.install(sign({**PERSONAL, "features": []})).watermark_free is False
    unbound = s.install(sign({**PERSONAL, "machine": None}))  # an offline file for any computer
    assert unbound.status == "valid" and unbound.watermark_free
    s.path.write_text("garbage", encoding="utf-8")
    assert s.state().status == "invalid"


class _Server(BaseHTTPRequestHandler):
    calls: ClassVar[list[tuple[str, dict]]] = []

    def log_message(self, *_args) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Server.calls.append((self.path, body))
        if self.path.endswith("/activate") and body["code"] == "ENVELOPE":  # the server's usual wrapping
            self._answer(
                200,
                {
                    "result": "success",
                    "code": 0,
                    "msg": None,
                    "model": {"license": sign({**PERSONAL, "machine": body["machine"]})},
                },
            )
        elif self.path.endswith("/activate") and body["code"] == "USED":
            self._answer(
                200, {"result": "fail", "code": 40901, "msg": "这个授权码已经激活在另一台电脑上", "model": None}
            )
        elif self.path.endswith("/activate") and body["code"] != "GOOD-CODE":
            self._answer(404, {"error": {"code": "not_found", "message": "授权码不存在"}})
        elif self.path.endswith(("/activate", "/refresh")):
            expires = "2099-01-01T00:00:00Z" if self.path.endswith("/refresh") else None
            self._answer(200, {"license": sign({**PERSONAL, "machine": body["machine"], "expires_at": expires})})
        else:
            self._answer(200, {"ok": True})

    def _answer(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_activation_refresh_and_release_with_the_server(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Server.calls.clear()
    try:
        s = store(tmp_path, f"http://127.0.0.1:{server.server_address[1]}")
        with pytest.raises(LicenseError, match="授权码不存在"):
            s.activate("BAD")
        with pytest.raises(LicenseError, match="另一台电脑"):
            s.activate("USED")
        assert s.activate("ENVELOPE").status == "valid"
        state = s.activate(" GOOD-CODE ")
        assert state.status == "valid" and state.expires_at is None
        path, body = _Server.calls[-1]
        assert path == "/api/kutoonlicense/activate" and body["code"] == "GOOD-CODE" and body["machine"] == MACHINE

        assert s.refresh().expires_at.year == 2099
        assert _Server.calls[-1][0] == "/api/kutoonlicense/refresh"

        assert s.deactivate().status == "none" and not s.path.exists()
        assert _Server.calls[-1][0] == "/api/kutoonlicense/deactivate"
    finally:
        server.shutdown()


def test_unreachable_server_says_so(tmp_path: Path) -> None:
    with pytest.raises(LicenseError, match="连不上授权服务器"):
        store(tmp_path, "http://127.0.0.1:9").activate("GOOD-CODE")


def test_export_keeps_the_mark_unless_licensed(tmp_path: Path, monkeypatch) -> None:
    chapter = tmp_path / "作品" / "第1话"
    chapter.mkdir(parents=True)
    Image.new("RGB", (100, 100), "white").save(chapter / "1.png")
    seen: list[dict] = []

    def export_chapter(*_args, **kw):
        seen.append(kw)
        return []

    monkeypatch.setattr("kutoon_engine.typeset.export.export_chapter", export_chapter)
    licenses = store(tmp_path / "data")
    service = ChapterService(ModelRegistry(), licenses=licenses)
    layout = service.layout(str(chapter))
    clean = CleanInfo(ran_at=datetime.now(UTC), solid=0, inpainted=0, folder=".comic_translate/clean")
    service.store.update(layout, lambda d: d.model_copy(update={"clean": clean}))

    def export(watermark: bool) -> dict:
        job, _folder = service.start_export(str(chapter), watermark=watermark)
        for _ in range(100):
            if service.jobs.get(job.id).state in ("succeeded", "failed"):
                break
            time.sleep(0.02)
        return seen[-1]

    assert "watermark" not in export(watermark=False), "asked to leave it off without a licence: kept"
    licenses.install(sign(PERSONAL))
    assert export(watermark=False)["watermark"] is None
    assert "watermark" not in export(watermark=True), "a licensed user may still keep it"
