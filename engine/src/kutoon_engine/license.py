"""Licences (M6): what lets an official build export without the 咕咚汉化 mark.

Everything stays usable without one; a licence only removes the mark. It is a small file:

    {"payload": "<base64url of the JSON below>", "signature": "<base64url Ed25519 signature>"}

    {"v": 1, "license_id": "…", "holder": "…", "tier": "personal|commercial|oem",
     "features": ["no-watermark"], "issued_at": "…", "expires_at": null | "…",
     "max_major": null | 1, "machine": null | "<machine id>"}

The server signs it with its private key; the engine checks it offline against the public keys it
embeds, so a licence keeps working without a network. A personal licence is bound to one computer
(`machine`); `expires_at` null is a perpetual licence for its major version (`max_major`), a date
a subscription. The buyer gets an activation code (online: exchanged here for a licence bound to
this computer) or, offline, the file itself.

The code is open (AGPL): a fork may remove all this, but may not call itself 咕咚汉化.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import platform
import ssl
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import certifi

from kutoon_engine import __version__
from kutoon_engine.schemas import LicenseState
from kutoon_engine.sfx.dictionary import user_data_dir

log = logging.getLogger(__name__)

LICENSE_FILE = "license.json"
SERVER_ENV = "KUTOON_LICENSE_SERVER"
KEYS_ENV = "KUTOON_LICENSE_KEYS"  # extra trusted public keys (base64, comma separated): development
DEFAULT_SERVER = "https://www.kutoon.com"
#: The client endpoints (docs/license-api.md): the website forwards /api/... to the console.
ACTIVATE, REFRESH, DEACTIVATE = (
    "/api/kutoonlicense/activate",
    "/api/kutoonlicense/refresh",
    "/api/kutoonlicense/deactivate",
)
#: The server's Ed25519 public keys (raw 32 bytes, base64). Several: a key can be rotated.
PUBLIC_KEYS: tuple[str, ...] = ()
NO_WATERMARK = "no-watermark"
TIMEOUT = 20.0


class LicenseError(Exception):
    """A licence could not be imported or activated; the message is for the user."""


@dataclass(frozen=True)
class Verified:
    payload: dict
    text: str


def machine_id() -> str:
    """This computer, stably and anonymously: a hash of the OS's own machine id."""
    raw = ""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True, timeout=5
            ).stdout
            raw = next((line.split('"')[-2] for line in out.splitlines() if "IOPlatformUUID" in line), "")
        elif sys.platform == "win32":
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | 0x0100
            ) as key:
                raw = str(winreg.QueryValueEx(key, "MachineGuid")[0])
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        log.exception("machine id unavailable; falling back to the network address")
    if not raw:
        raw = f"{uuid.getnode():012x}{platform.node()}"
    return hashlib.sha256(f"kutoon:{raw}".encode()).hexdigest()[:32]


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def trusted_keys() -> list[bytes]:
    extra = [k.strip() for k in os.environ.get(KEYS_ENV, "").split(",") if k.strip()]
    keys = []
    for k in (*PUBLIC_KEYS, *extra):
        try:
            raw = base64.b64decode(k)
        except ValueError:
            continue
        if len(raw) == 32:
            keys.append(raw)
    return keys


def verify(text: str) -> Verified:
    """The licence's payload when one of our keys signed it; LicenseError otherwise."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        wrapper = json.loads(text)
        payload_bytes = _b64decode(wrapper["payload"])
        signature = _b64decode(wrapper["signature"])
    except (ValueError, KeyError, TypeError):
        raise LicenseError("这不是咕咚汉化的授权文件（格式不对）") from None
    for key in trusted_keys():
        try:
            Ed25519PublicKey.from_public_bytes(key).verify(signature, payload_bytes)
        except InvalidSignature:
            continue
        try:
            payload = json.loads(payload_bytes)
        except ValueError:
            break
        if isinstance(payload, dict):
            return Verified(payload, text)
        break
    raise LicenseError("授权文件的签名无效：不是官方签发，或者内容被改动过")


def _when(value) -> datetime | None:
    if not value:
        return None
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _major(version: str) -> int:
    try:
        return int(version.split(".")[0])
    except ValueError:
        return 0


class LicenseStore:
    """The licence of this computer: `<user data>/license.json`, verified on every read."""

    def __init__(self, root: Path | None = None, server: str | None = None) -> None:
        self.root = root or user_data_dir()
        self.server = (server or os.environ.get(SERVER_ENV, "").strip() or DEFAULT_SERVER).rstrip("/")
        self._lock = threading.Lock()
        self._machine: str | None = None
        self._ssl = ssl.create_default_context(cafile=certifi.where())

    @property
    def path(self) -> Path:
        return self.root / LICENSE_FILE

    @property
    def machine(self) -> str:
        if self._machine is None:
            self._machine = machine_id()
        return self._machine

    # -- state -------------------------------------------------------------------------------

    def state(self, now: datetime | None = None) -> LicenseState:
        base = {"machine": self.machine, "server": self.server, "watermark_free": False}
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            return LicenseState(status="none", message="未授权：导出的图片带「咕咚汉化」水印", **base)
        try:
            verified = verify(text)
        except LicenseError as exc:
            return LicenseState(status="invalid", message=str(exc), **base)
        return self._judge(verified.payload, now or datetime.now(UTC), base)

    def _judge(self, p: dict, now: datetime, base: dict) -> LicenseState:
        try:
            expires, issued = _when(p.get("expires_at")), _when(p.get("issued_at"))
        except ValueError:
            return LicenseState(status="invalid", message="授权文件的日期无法识别", **base)
        info = {
            "license_id": p.get("license_id"),
            "holder": p.get("holder"),
            "tier": p.get("tier"),
            "features": [str(f) for f in p.get("features") or []],
            "issued_at": issued,
            "expires_at": expires,
            "max_major": p.get("max_major"),
        }
        if p.get("machine") and p["machine"] != self.machine:
            return LicenseState(
                status="other_machine",
                message="这份授权激活在另一台电脑上：请在那台电脑上释放，或重新激活",
                **info,
                **base,
            )
        if p.get("max_major") is not None and _major(__version__) > int(p["max_major"]):
            return LicenseState(
                status="old_version",
                message=f"这份授权适用于 {p['max_major']}.x 版本，当前是 {__version__}，升级授权后可去水印",
                **info,
                **base,
            )
        if expires is not None and now >= expires:
            return LicenseState(
                status="expired", message=f"授权已于 {expires:%Y-%m-%d} 到期，续期后点「刷新授权」", **info, **base
            )
        free = NO_WATERMARK in info["features"]
        until = f"，有效期至 {expires:%Y-%m-%d}" if expires else ""
        return LicenseState(
            status="valid",
            message=f"已授权给 {info['holder'] or '你'}{until}" + ("" if free else "（不含去水印）"),
            **info,
            **{**base, "watermark_free": free},
        )

    def watermark_free(self) -> bool:
        return self.state().watermark_free

    # -- changes -----------------------------------------------------------------------------

    def install(self, text: str) -> LicenseState:
        """Keep a licence file (imported, or answered by the server) once it verifies."""
        text = text.strip()
        verified = verify(text)
        state = self._judge(
            verified.payload,
            datetime.now(UTC),
            {"machine": self.machine, "server": self.server, "watermark_free": False},
        )
        if state.status == "other_machine":
            raise LicenseError("这份授权文件绑定的是另一台电脑，不能在这台电脑上使用")
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
        return self.state()

    def activate(self, code: str) -> LicenseState:
        answer = self._post(ACTIVATE, {"code": code.strip(), **self._client()})
        return self.install(_license_text(answer))

    def refresh(self) -> LicenseState:
        """A renewed or upgraded licence for the one installed (subscriptions, new versions)."""
        text = self._installed_text()
        answer = self._post(REFRESH, {"license": text, **self._client()})
        return self.install(_license_text(answer))

    def deactivate(self) -> LicenseState:
        """Give this computer's seat back (to move the licence), then forget it here."""
        text = self._installed_text()
        self._post(DEACTIVATE, {"license": text, **self._client()})
        with self._lock:
            self.path.unlink(missing_ok=True)
        return self.state()

    def remove(self) -> LicenseState:
        with self._lock:
            self.path.unlink(missing_ok=True)
        return self.state()

    def _installed_text(self) -> str:
        try:
            return self.path.read_text(encoding="utf-8")
        except OSError:
            raise LicenseError("这台电脑还没有授权") from None

    def _client(self) -> dict:
        return {"machine": self.machine, "app_version": __version__, "platform": sys.platform}

    def _post(self, path: str, body: dict) -> dict:
        request = urllib.request.Request(
            self.server + path, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT, context=self._ssl) as response:
                answer = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            try:
                answer = json.loads(exc.read())
            except ValueError:
                answer = {}
            raise LicenseError(_message(answer) or f"授权服务器拒绝了请求（HTTP {exc.code}）") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise LicenseError(f"连不上授权服务器：{exc}。也可以向我们索取授权文件后离线导入") from None
        # The console's envelope ({"result": "success", "code": 0, "msg": null, "model": {...}}).
        if not isinstance(answer, dict):
            return {}
        if answer.get("result") == "fail" or ("code" in answer and answer.get("code") not in (0, "0")):
            raise LicenseError(_message(answer) or "授权服务器拒绝了请求")
        for key in ("model", "data"):
            if isinstance(answer.get(key), dict):
                return answer[key]
        return answer


def _message(answer) -> str | None:
    if not isinstance(answer, dict):
        return None
    error = answer.get("error") if isinstance(answer.get("error"), dict) else {}
    return error.get("message") or answer.get("msg") or answer.get("message")


def _license_text(answer: dict) -> str:
    text = answer.get("license") if isinstance(answer, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise LicenseError("授权服务器没有返回授权文件")
    return text
