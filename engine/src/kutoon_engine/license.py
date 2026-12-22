"""Licences (M6): what lets an official build export without the 咕咚汉化 mark.

Everything stays usable without one; a licence only removes the mark. It is fully offline (user's
decision, 2026-12-22): the app shows this computer's **machine code**; the buyer sends it to us; our
back office enters it with the licence terms (its validity period is fixed in the code) and
computes an **activation code** signed with our Ed25519 private key; the buyer pastes that code
into the app, which checks it against the public keys it embeds. The app never talks to a server.

Activation code (version 1): Crockford Base32 of these bytes, grouped by 5 with dashes.

    0      version            1   (= 1)
    1-4    serial             4   licence number (big endian)
    5-14   machine            10  the machine code's bytes
    15     tier               1   1 personal, 2 commercial, 3 oem
    16     features           1   bit 0: no watermark
    17-18  issued             2   days since 2026-01-01
    19-20  expires            2   last valid day, days since 2026-01-01; 0 = never
    21     max_major          1   last major version covered; 255 = any
    22-85  signature          64  Ed25519 over bytes 0-21

The code is open (AGPL): a fork may remove all this, but may not call itself 咕咚汉化.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import platform
import struct
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from kutoon_engine import __version__
from kutoon_engine.schemas import LicenseState
from kutoon_engine.sfx.dictionary import user_data_dir

log = logging.getLogger(__name__)

LICENSE_FILE = "license.txt"
KEYS_ENV = "KUTOON_LICENSE_KEYS"  # extra trusted public keys (base64, comma separated): development
#: Our Ed25519 public keys (raw 32 bytes, base64). Several: a key can be rotated.
PUBLIC_KEYS: tuple[str, ...] = (
    "m8b1mmNxuDApfJsbrTyxSkY5bH9EzilfH6rqdsuoHOk=",  # k1, 2026-12-22 (private key: fav_pro console's production config)
)
VERSION = 1
EPOCH = date(2026, 1, 1)
MACHINE_BYTES = 10
BODY = struct.Struct(">BI10sBBHHB")  # 22 bytes, signed
SIGNATURE_BYTES = 64
CODE_BYTES = BODY.size + SIGNATURE_BYTES
TIERS = {1: "personal", 2: "commercial", 3: "oem"}
NO_WATERMARK = "no-watermark"
ANY_MAJOR = 255

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford: no I L O U
_DECODE = {c: i for i, c in enumerate(_ALPHABET)} | {"O": 0, "I": 1, "L": 1}


class LicenseError(Exception):
    """An activation code could not be used; the message is for the user."""


# -- encoding -----------------------------------------------------------------------------------


def b32encode(data: bytes) -> str:
    length = (len(data) * 8 + 4) // 5
    bits = int.from_bytes(data, "big") << (length * 5 - len(data) * 8)
    return "".join(_ALPHABET[(bits >> (5 * (length - 1 - i))) & 31] for i in range(length))


def b32decode(text: str, size: int) -> bytes:
    letters = [c for c in text.upper() if c not in "-_ \t\r\n"]
    bits = 0
    for c in letters:
        if c not in _DECODE:
            raise LicenseError("授权码里有无法识别的字符，请完整复制后粘贴")
        bits = (bits << 5) | _DECODE[c]
    extra = len(letters) * 5 - size * 8
    if not 0 <= extra < 5:
        raise LicenseError("授权码长度不对，请完整复制后粘贴")
    return (bits >> extra).to_bytes(size, "big")


def group(text: str, size: int = 5) -> str:
    return "-".join(text[i : i + size] for i in range(0, len(text), size))


# -- this computer ------------------------------------------------------------------------------


def machine_id() -> str:
    """This computer, stably and anonymously: a hash of the OS's own machine id (hex)."""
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
    return hashlib.sha256(f"kutoon:{raw}".encode()).hexdigest()


def machine_bytes(machine: str) -> bytes:
    return bytes.fromhex(machine)[:MACHINE_BYTES]


def machine_code(machine: str) -> str:
    """What the buyer sends us: 16 letters, XXXX-XXXX-XXXX-XXXX."""
    return group(b32encode(machine_bytes(machine)), 4)


def parse_machine_code(code: str) -> bytes:
    try:
        return b32decode(code, MACHINE_BYTES)
    except LicenseError:
        raise LicenseError("机器码不对：应为 16 位，形如 XXXX-XXXX-XXXX-XXXX") from None


# -- activation codes ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Terms:
    serial: int
    machine: bytes
    tier: str
    features: tuple[str, ...]
    issued: date
    expires: date | None  # the last valid day; None: perpetual (for `max_major`)
    max_major: int | None


def _day(d: date | None) -> int:
    return 0 if d is None else (d - EPOCH).days


def _date(days: int) -> date | None:
    return None if days == 0 else EPOCH + timedelta(days=days)


def body_bytes(t: Terms) -> bytes:
    tier = next(k for k, v in TIERS.items() if v == t.tier)
    flags = 1 if NO_WATERMARK in t.features else 0
    major = ANY_MAJOR if t.max_major is None else t.max_major
    return BODY.pack(VERSION, t.serial, t.machine, tier, flags, _day(t.issued), _day(t.expires), major)


def issue(private_key, terms: Terms) -> str:
    """An activation code for `terms`, signed with `private_key` (an Ed25519PrivateKey): what our
    back office computes (reference implementation, and the tests). The app only verifies."""
    body = body_bytes(terms)
    return group(b32encode(body + private_key.sign(body)))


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


def verify(code: str) -> Terms:
    """The terms of an activation code one of our keys signed; LicenseError otherwise."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    data = b32decode(code, CODE_BYTES)
    body, signature = data[: BODY.size], data[BODY.size :]
    for key in trusted_keys():
        try:
            Ed25519PublicKey.from_public_bytes(key).verify(signature, body)
        except InvalidSignature:
            continue
        version, serial, machine, tier, flags, issued, expires, major = BODY.unpack(body)
        if version != VERSION or tier not in TIERS:
            break
        return Terms(
            serial=serial,
            machine=machine,
            tier=TIERS[tier],
            features=(NO_WATERMARK,) if flags & 1 else (),
            issued=_date(issued) or EPOCH,
            expires=_date(expires),
            max_major=None if major == ANY_MAJOR else major,
        )
    raise LicenseError("授权码无效：不是官方签发，或者抄错了")


def _major(version: str) -> int:
    try:
        return int(version.split(".")[0])
    except ValueError:
        return 0


def _moment(d: date | None) -> datetime | None:
    return datetime(d.year, d.month, d.day, tzinfo=UTC) if d else None


# -- the licence of this computer ---------------------------------------------------------------


class LicenseStore:
    """The activation code entered on this computer (`<user data>/license.txt`), checked on every read."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or user_data_dir()
        self._lock = threading.Lock()
        self._machine: str | None = None

    @property
    def path(self) -> Path:
        return self.root / LICENSE_FILE

    @property
    def machine(self) -> str:
        if self._machine is None:
            self._machine = machine_id()
        return self._machine

    def state(self, today: date | None = None) -> LicenseState:
        base = {"machine": machine_code(self.machine), "watermark_free": False}
        try:
            code = self.path.read_text(encoding="utf-8").strip()
        except OSError:
            return LicenseState(status="none", message="未授权：导出的图片带「咕咚汉化」水印", **base)
        try:
            terms = verify(code)
        except LicenseError as exc:
            return LicenseState(status="invalid", message=str(exc), **base)
        return self._judge(terms, today or datetime.now(UTC).date(), base)

    def _judge(self, terms: Terms, today: date, base: dict) -> LicenseState:
        info = {
            "license_id": f"{terms.serial:06d}",
            "tier": terms.tier,
            "features": list(terms.features),
            "issued_at": _moment(terms.issued),
            "expires_at": _moment(terms.expires),
            "max_major": terms.max_major,
        }
        if terms.machine != machine_bytes(self.machine):
            message = "这个授权码是给另一台电脑的：请把本机的机器码发给我们"
            return LicenseState(status="other_machine", message=message, **info, **base)
        if terms.max_major is not None and _major(__version__) > terms.max_major:
            message = f"这个授权适用于 {terms.max_major}.x 版本，当前是 {__version__}，升级授权后可去水印"
            return LicenseState(status="old_version", message=message, **info, **base)
        if terms.expires is not None and today > terms.expires:
            message = f"授权已于 {terms.expires:%Y-%m-%d} 到期，续期后输入新的授权码"
            return LicenseState(status="expired", message=message, **info, **base)
        free = NO_WATERMARK in terms.features
        until = f"，有效期至 {terms.expires:%Y-%m-%d}" if terms.expires else "，长期有效"
        message = "已授权" + until + ("" if free else "（不含去水印）")
        return LicenseState(status="valid", message=message, **info, **{**base, "watermark_free": free})

    def watermark_free(self) -> bool:
        return self.state().watermark_free

    def install(self, code: str) -> LicenseState:
        """Keep an activation code once it verifies and is for this computer."""
        terms = verify(code)
        if terms.machine != machine_bytes(self.machine):
            raise LicenseError("这个授权码是给另一台电脑的：请核对发给我们的机器码")
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(group(b32encode(b32decode(code, CODE_BYTES))), encoding="utf-8")
            tmp.replace(self.path)
        return self.state()

    def remove(self) -> LicenseState:
        with self._lock:
            self.path.unlink(missing_ok=True)
        return self.state()
