"""The engine's lettering against the Swift app's, region by region (M5 P2 acceptance).

    # 1. the reference, from the app's own typesetter (EngineKit test harness)
    COMIC_LAYOUT_DUMP=<chapter> COMIC_LAYOUT_OUT=ref.json swift test --filter dumpChapterLayouts
    # 2. the comparison
    uv run python -m kutoon_engine.eval.typeset_parity <chapter> ref.json [-o report.json]

Same: font size within 1 px and the same lines (SFX, whose size is measured on the original's ink:
within 3%, angle within 2°, centre within 5% of the size). Acceptance (user, 2026-12-19): at least 95% same;
every other region is shown side by side and must not be worse (no stub lines, no overflow, no
word torn apart).
"""

from __future__ import annotations

import argparse
import json
import math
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
        if region is None:
            continue
        got = letter(region, slices[want["slice"]], layout.width, slices=list(slices.values()))
        if got is None:
            rows.append({"id": want["id"], "status": "missing", "want": want["lines"]})
            continue
        sfx = is_sfx(region)
        same_lines = got.lines == want["lines"]
        if sfx:
            # Sizes measured on the original's ink are continuous: a few percent of a 300 px
            # character is resampling, not a different lettering.
            size = want["fontSize"]
            want_c = (want["area"][0] + want["area"][2] / 2, want["area"][1] + want["area"][3] / 2)
            moved = math.hypot(got.area.mid_x - want_c[0], got.area.mid_y - want_c[1])
            same_size = (
                abs(got.font_size - size) <= max(1, 0.03 * size)
                and abs(got.rotation - want["rotation"]) <= math.radians(2)
                and moved <= 0.05 * size
            )
        else:
            same_size = abs(got.font_size - want["fontSize"]) <= 1
        rows.append(
            {
                "id": want["id"],
                "kind": "sfx" if sfx else want["kind"],
                "font": [want["fontName"], got.style.font_name],
                "rotation": [round(want["rotation"], 3), round(got.rotation, 3)],
                "center": [
                    [round(want["area"][0] + want["area"][2] / 2), round(want["area"][1] + want["area"][3] / 2)],
                    [round(got.area.mid_x), round(got.area.mid_y)],
                ],
                "status": "same" if same_size and same_lines else "different",
                "size": [want["fontSize"], got.font_size],
                "lines": [want["lines"], got.lines],
            }
        )

    def summary(rs: list[dict]) -> dict:
        same = sum(r["status"] == "same" for r in rs)
        return {"compared": len(rs), "same": same, "share": round(same / max(1, len(rs)), 3)}

    sfx_rows = [r for r in rows if r.get("kind") == "sfx"]
    other = [r for r in rows if r.get("kind") != "sfx"]
    return {**summary(rows), "dialogue": summary(other), "sfx": summary(sfx_rows), "rows": rows}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kutoon_engine.eval.typeset_parity")
    parser.add_argument("chapter", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("-o", "--out", type=Path)
    args = parser.parse_args(argv)
    report = compare(args.chapter, args.reference)
    print(f"same {report['same']}/{report['compared']} ({report['share']:.1%})")
    for part in ("dialogue", "sfx"):
        p = report[part]
        print(f"  {part}: {p['same']}/{p['compared']} ({p['share']:.1%})")
    for r in report["rows"]:
        if r["status"] != "same":
            print(f"  {r['id']} {r['status']}: size {r.get('size')} lines {r.get('lines') or r.get('want')}")
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
