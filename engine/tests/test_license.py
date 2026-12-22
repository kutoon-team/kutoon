"""Licences (M6), offline: the app shows a machine code, we compute an activation code from it (with
its validity period), the app checks the code against our keys. What it unlocks: an export
without the mark."""

from __future__ import annotations

import base64
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from PIL import Image

from kutoon_engine import license as lic
from kutoon_engine import license_tool
from kutoon_engine.license import LicenseError, LicenseStore, Terms, issue, machine_code, parse_machine_code
from kutoon_engine.review.service import ChapterService
from kutoon_engine.runtime.models import ModelRegistry
from kutoon_engine.schemas import CleanInfo

KEY = Ed25519PrivateKey.generate()
OTHER = Ed25519PrivateKey.generate()
MACHINE = "ab" * 32
TODAY = datetime.now(UTC).date()


def public(key: Ed25519PrivateKey) -> str:
    return base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def terms(**change) -> Terms:
    base = {
        "serial": 123,
        "machine": parse_machine_code(machine_code(MACHINE)),
        "tier": "personal",
        "features": (lic.NO_WATERMARK,),
        "issued": TODAY,
        "expires": TODAY + timedelta(days=364),
        "max_major": None,
    }
    return Terms(**{**base, **change})


@pytest.fixture(autouse=True)
def trusted(monkeypatch):
    monkeypatch.setenv(lic.KEYS_ENV, public(KEY))
    monkeypatch.setattr(lic, "machine_id", lambda: MACHINE)


def test_codes_round_trip_and_survive_how_people_paste_them() -> None:
    code = issue(KEY, terms())
    assert len(code.replace("-", "")) == 138 and lic.verify(code) == terms()
    assert lic.verify(code.lower().replace("-", " ") + "\n") == terms(), "case, spaces and line breaks"
    assert lic.verify(code.replace("0", "O").replace("1", "I")) == terms(), "O/0 and I/1 confusions"
    mc = machine_code(MACHINE)
    assert len(mc) == 19 and mc.count("-") == 3 and parse_machine_code(mc.lower()) == bytes.fromhex(MACHINE)[:10]


def test_without_a_licence_exports_carry_the_mark(tmp_path: Path) -> None:
    state = LicenseStore(tmp_path).state()
    assert (state.status, state.watermark_free, state.machine) == ("none", False, machine_code(MACHINE))


def test_a_code_for_this_computer_unlocks_the_export_until_it_expires(tmp_path: Path) -> None:
    s = LicenseStore(tmp_path)
    state = s.install(issue(KEY, terms()))
    assert (state.status, state.watermark_free, state.tier, state.license_id) == ("valid", True, "personal", "000123")
    assert state.expires_at.date() == TODAY + timedelta(days=364)
    assert s.state(TODAY + timedelta(days=364)).status == "valid", "the last day still counts"
    after = s.state(TODAY + timedelta(days=365))
    assert (after.status, after.watermark_free) == ("expired", False), "the fixed period ended: the mark is back"
    assert s.install(issue(KEY, terms(expires=None))).message.endswith("长期有效")


def test_what_a_code_does_not_cover(tmp_path: Path, monkeypatch) -> None:
    s = LicenseStore(tmp_path)
    with pytest.raises(LicenseError, match="不是官方签发"):
        s.install(issue(OTHER, terms()))
    with pytest.raises(LicenseError, match="另一台电脑"):
        s.install(issue(KEY, terms(machine=b"\x01" * 10)))
    code = issue(KEY, terms()).replace("-", "")
    with pytest.raises(LicenseError):
        s.install(code[:20] + ("Z" if code[20] != "Z" else "Y") + code[21:])  # one letter changed
    with pytest.raises(LicenseError, match="长度不对"):
        s.install(code[:-5])
    assert s.install(issue(KEY, terms(features=()))).watermark_free is False
    monkeypatch.setattr(lic, "__version__", "2.0.0")
    assert s.install(issue(KEY, terms(max_major=1))).status == "old_version"
    s.path.write_text("garbage", encoding="utf-8")
    assert s.state().status == "invalid"


def test_our_tool_makes_keys_and_codes(tmp_path: Path, monkeypatch, capsys) -> None:
    key = tmp_path / "k.pem"
    assert license_tool.main(["keygen", str(key)]) == 0
    pub = capsys.readouterr().out.split("public key:")[1].strip()
    monkeypatch.setenv(lic.KEYS_ENV, pub)
    args = ["issue", "--key", str(key), "--machine", machine_code(MACHINE), "--serial", "7", "--days", "30"]
    assert license_tool.main(args) == 0
    code = capsys.readouterr().out.strip()
    state = LicenseStore(tmp_path).install(code)
    assert state.status == "valid" and state.expires_at.date() == TODAY + timedelta(days=29)
    assert license_tool.main([*args[:-2], "--forever", "--days", "3"]) == 2, "one validity only"


def test_export_keeps_the_mark_unless_licensed(tmp_path: Path, monkeypatch) -> None:
    chapter = tmp_path / "作品" / "第1话"
    chapter.mkdir(parents=True)
    Image.new("RGB", (100, 100), "white").save(chapter / "1.png")
    seen: list[dict] = []
    monkeypatch.setattr("kutoon_engine.typeset.export.export_chapter", lambda *_a, **kw: seen.append(kw) or [])
    licenses = LicenseStore(tmp_path / "data")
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
    licenses.install(issue(KEY, terms()))
    assert export(watermark=False)["watermark"] is None
    assert "watermark" not in export(watermark=True), "a licensed user may still keep it"
