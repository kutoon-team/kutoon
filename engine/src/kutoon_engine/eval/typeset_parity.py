"""The engine's lettering against the Swift app's, region by region (M5 P2 acceptance).

    # 1. the reference, from the app's own typesetter (EngineKit test harness)
    COMIC_LAYOUT_DUMP=<chapter> COMIC_LAYOUT_OUT=ref.json swift test --filter dumpChapterLayouts
    # 2. the comparison
    uv run python -m kutoon_engine.eval.typeset_parity <chapter> ref.json [-o report.json]

Same: font size within 1 px and the same lines. Acceptance (user, 2026-12-19): at least 95% same;
every other region is shown side by side and must not be worse (no stub lines, no overflow, no
word torn apart).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from kutoon_engine.review.store import RegionStore
from kutoon_engine.strip import build_layout
from kutoon_engine.typeset.layout import is_sfx
from kutoon_engine.typeset.lettering import SliceImages, letter


def load_slices(raw: Path) -> tuple[object, dict[str, SliceImages]]:
    layout = build_layout(raw.resolve())
    slices = {}
    for s in layout.slices:
        stem = Path(s.file).stem
        clean_path = raw / ".comic_translate" / "clean" / f"{stem}.png"
        if not clean_path.is_file():
            continue
        clean = np.asarray(Image.open(clean_path).convert("RGB"))
        original = np.asarray(Image.open(raw / s.file).convert("RGB"))
        slices[s.file] = SliceImages(s.file, clean, original, s.scale, s.offset_y, s.strip_height)
    return layout, slices


def compare(raw: Path, ref_path: Path) -> dict:
    layout, slices = load_slices(raw)
    doc = RegionStore().load(layout)
    by_id = {r.id: r for r in doc.regions}
    ref = json.loads(ref_path.read_text(encoding="utf-8"))
    rows = []
    for want in ref["regions"]:
        region = by_id.get(want["id"])
        if region is None or is_sfx(region):
            continue
        got = letter(region, slices[want["slice"]], layout.width)
        if got is None:
            rows.append({"id": want["id"], "status": "missing", "want": want["lines"]})
            continue
        same_size = abs(got.font_size - want["fontSize"]) <= 1
        same_lines = got.lines == want["lines"]
        rows.append(
            {
                "id": want["id"],
                "kind": want["kind"],
                "status": "same" if same_size and same_lines else "different",
                "size": [want["fontSize"], got.font_size],
                "lines": [want["lines"], got.lines],
            }
        )
    same = sum(r["status"] == "same" for r in rows)
    return {"compared": len(rows), "same": same, "share": round(same / max(1, len(rows)), 3), "rows": rows}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kutoon_engine.eval.typeset_parity")
    parser.add_argument("chapter", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("-o", "--out", type=Path)
    args = parser.parse_args(argv)
    report = compare(args.chapter, args.reference)
    print(f"same {report['same']}/{report['compared']} ({report['share']:.1%})")
    for r in report["rows"]:
        if r["status"] != "same":
            print(f"  {r['id']} {r['status']}: size {r.get('size')} lines {r.get('lines') or r.get('want')}")
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
