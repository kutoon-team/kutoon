from __future__ import annotations

import argparse
import sys

from kutoon_engine.assets.store import AssetError, ModelStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kutoon_engine.assets")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show known models and whether they are installed")
    fetch = sub.add_parser("fetch", help="download and verify a model")
    fetch.add_argument("models", nargs="+")
    args = parser.parse_args(argv)

    store = ModelStore()
    if args.command == "list":
        print(f"models dir: {store.root}")
        for name, spec in sorted(store.specs.items()):
            mark = "installed" if store.is_installed(name) else "missing"
            size = sum(f.size for f in spec.files) / 1e6
            print(f"  {name:<20} {mark:<10} {size:8.1f} MB  {spec.license:<12} {spec.description}")
        return 0

    for name in args.models:
        last = -1

        def progress(done: int, total: int, name: str = name) -> None:
            nonlocal last
            pct = done * 100 // total
            if pct != last:
                last = pct
                print(f"\r{name}: {pct:3d}% ({done / 1e6:.1f}/{total / 1e6:.1f} MB)", end="", file=sys.stderr)

        try:
            store.fetch(name, progress)
        except AssetError as exc:
            print(f"\nerror: {exc}", file=sys.stderr)
            return 1
        print(f"\r{name}: ok -> {store.root / name}" + " " * 20, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
