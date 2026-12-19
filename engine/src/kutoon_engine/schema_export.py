"""Export the wire contract to `shared/schema/*.schema.json`.

uv run python -m kutoon_engine.schema_export          # write files
uv run python -m kutoon_engine.schema_export --check  # fail if files are stale (CI)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kutoon_engine.schemas import EXPORTED_MODELS

DEFAULT_OUT = Path(__file__).resolve().parents[3] / "shared" / "schema"


def render() -> dict[str, str]:
    out: dict[str, str] = {}
    for stem, model in EXPORTED_MODELS.items():
        # Requests are what a client sends (defaults may be left out); the rest is what it receives.
        mode = "validation" if stem.endswith("_request") else "serialization"
        schema = model.model_json_schema(by_alias=True, mode=mode)
        out[f"{stem}.schema.json"] = json.dumps(schema, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="exit 1 if exported files differ")
    args = parser.parse_args(argv)

    stale: list[str] = []
    for name, text in render().items():
        path = args.out / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8").replace("\r\n", "\n") != text:
                stale.append(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {path}")

    if stale:
        print(f"stale schema files: {', '.join(stale)} (run schema_export)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
