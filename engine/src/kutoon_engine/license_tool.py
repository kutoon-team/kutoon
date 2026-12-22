"""Our side of licences: make the key pair, compute an activation code from a machine code.

    python -m kutoon_engine.license_tool keygen kutoon-license.pem
    python -m kutoon_engine.license_tool issue --key kutoon-license.pem --machine 7QH2-M4KD-9XWA-3TZN \\
        --serial 123 --days 365 [--tier personal] [--major 1] [--forever]

The private key never ships with the app and never goes into the repository; the printed public
key goes into `license.PUBLIC_KEYS`. The back office (fav_admin) computes the same codes
(docs/license-api.md); this tool is its reference and works without it.
"""

from __future__ import annotations

import argparse
import base64
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from kutoon_engine.license import NO_WATERMARK, Terms, issue, parse_machine_code, verify


def _load(path: Path):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    return load_pem_private_key(path.read_bytes(), password=None)


def public_key(private) -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return base64.b64encode(private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kutoon_engine.license_tool")
    commands = parser.add_subparsers(dest="command", required=True)
    keygen = commands.add_parser("keygen", help="make a key pair: the private key file, the public key printed")
    keygen.add_argument("out", type=Path)
    make = commands.add_parser("issue", help="an activation code for a machine code")
    make.add_argument("--key", type=Path, required=True)
    make.add_argument("--machine", required=True, help="the buyer's machine code")
    make.add_argument("--serial", type=int, required=True, help="licence number (0-4294967295)")
    make.add_argument("--tier", choices=["personal", "commercial", "oem"], default="personal")
    make.add_argument("--days", type=int, help="valid for this many days from today")
    make.add_argument("--until", type=date.fromisoformat, help="or: the last valid day (YYYY-MM-DD)")
    make.add_argument("--forever", action="store_true", help="or: no end date")
    make.add_argument("--major", type=int, help="last major version covered (default: any)")
    make.add_argument("--issued", type=date.fromisoformat, help="issue date (default: today, UTC); for cross-checks")
    args = parser.parse_args(argv)

    if args.command == "keygen":
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

        if args.out.exists():
            print(f"{args.out} already exists", file=sys.stderr)
            return 1
        private = Ed25519PrivateKey.generate()
        args.out.write_bytes(private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        args.out.chmod(0o600)
        print(f"private key: {args.out} (keep it secret)\npublic key:  {public_key(private)}")
        return 0

    today = args.issued or datetime.now(UTC).date()
    if sum(x is not None and x is not False for x in (args.days, args.until, args.forever or None)) != 1:
        print("give exactly one of --days, --until, --forever", file=sys.stderr)
        return 2
    expires = None if args.forever else args.until or today + timedelta(days=args.days - 1)
    terms = Terms(
        serial=args.serial,
        machine=parse_machine_code(args.machine),
        tier=args.tier,
        features=(NO_WATERMARK,),
        issued=today,
        expires=expires,
        max_major=args.major,
    )
    code = issue(_load(args.key), terms)
    import os

    os.environ["KUTOON_LICENSE_KEYS"] = public_key(_load(args.key))
    assert verify(code) == terms
    print(code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
