"""Measure translation quality against a reference scanlation, blind.

    # 1. reference set: OCR the scanlation's Chinese at the position of every bubble
    uv run python -m kutoon_engine.eval.translation refset samples/<series>/<chapter> -o refset.json
    # 2. snapshot the current translations of a chapter as a candidate
    uv run python -m kutoon_engine.eval.translation snapshot samples/<series>/<chapter>/raw -o PROD.json
    # 3. blind judge any number of candidates (+ the human reference) with deepseek-reasoner
    uv run python -m kutoon_engine.eval.translation judge refset.json A.json B.json -o judge.json

Judging (2026-11-05 method): each item shows the Korean source, three lines of context on each
side and every candidate under a shuffled letter, never its origin. The judge scores meaning
(1-5) and fluency (1-5) and names meaning errors. It is DeepSeek judging DeepSeek, so read the
named errors yourself rather than trusting small score differences; the human reference scores
low partly because of OCR noise in its text.
"""

from __future__ import annotations

import argparse
import io
import json
import random
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from kutoon_engine.eval.prompts import JUDGE_SYSTEM
from kutoon_engine.eval.reference import build_reference
from kutoon_engine.llm import ChatClient, deepseek_client
from kutoon_engine.review.store import RegionStore
from kutoon_engine.strip import StripReader, build_layout


def _ocr_zh(image) -> str:
    import Vision
    from Foundation import NSData

    buf = io.BytesIO()
    image.save(buf, "PNG")
    data = buf.getvalue()
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
        NSData.dataWithBytes_length_(data, len(data)), None
    )
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_(["zh-Hans"])
    request.setUsesLanguageCorrection_(True)
    handler.performRequests_error_([request], None)
    lines = []
    for o in request.results() or []:
        box = o.boundingBox()
        lines.append((1 - (box.origin.y + box.size.height), box.origin.x, str(o.topCandidates_(1)[0].string())))
    lines.sort(key=lambda t: (round(t[0], 2), t[1]))
    return "\n".join(t[2] for t in lines)


def build_refset(chapter: Path) -> list[dict]:
    """Bubble regions of `<chapter>/raw` with the scanlation's text OCR'd at the aligned position."""
    raw = StripReader(build_layout(chapter / "raw"))
    ref = StripReader(build_layout(chapter / "ref"))
    offsets = [(y, dy) for y, dy, _ in build_reference(raw, ref).offsets if dy is not None]
    ys = np.array([o[0] for o in offsets], float)
    dys = np.array([o[1] for o in offsets], float)
    doc = RegionStore().load(raw.layout)
    rows = []
    for number, region in enumerate(doc.regions, 1):
        if region.kind.value != "bubble" or not region.source_text:
            continue
        x0, y0, x1, y1 = region.bubble_box or region.text_box or [0, 0, 0, 0]
        dy = float(np.interp((y0 + y1) / 2, ys, dys))
        margin = 30
        top, bottom = int(max(0, y0 + dy - margin)), int(min(ref.layout.height, y1 + dy + margin))
        crop = ref.crop(top, bottom).crop(
            (int(max(0, x0 - margin)), 0, int(min(raw.layout.width, x1 + margin)), bottom - top)
        )
        rows.append({"n": number, "source": region.source_text, "ref": _ocr_zh(crop)})
    return rows


def snapshot(chapter_raw: Path) -> dict[str, str]:
    doc = RegionStore().load(build_layout(chapter_raw))
    return {str(i): r.translation for i, r in enumerate(doc.regions, 1) if r.translation}


def judge(refset: list[dict], candidates: dict[str, dict[str, str]], client: ChatClient, seed: int = 7) -> dict:
    random.seed(seed)
    order = {str(x["n"]): i for i, x in enumerate(refset)}
    plans: dict[str, dict[str, str]] = {}
    payload = []
    for row in refset:
        rid = str(row["n"])
        if not row["ref"].strip():
            continue
        cands = {name: c.get(rid, "") for name, c in candidates.items()}
        cands["REF"] = row["ref"]
        names = list(cands)
        random.shuffle(names)
        letters = "ABCDEFGHIJ"[: len(names)]
        plans[rid] = dict(zip(letters, names, strict=True))
        pos = order[rid]
        context = [
            (refset[k]["source"] or "").replace("\n", " ")
            for k in range(max(0, pos - 3), min(len(refset), pos + 4))
            if k != pos
        ]
        payload.append(
            {
                "id": rid,
                "source": row["source"],
                "context": context,
                "candidates": {letter: cands[name] for letter, name in plans[rid].items()},
            }
        )

    def run(chunk: list[dict]) -> list[dict]:
        result, _ = client.chat_json(
            JUDGE_SYSTEM, json.dumps({"items": chunk}, ensure_ascii=False), total=900, max_tokens=32000
        )
        return [x for x in result.get("items") or [] if isinstance(x, dict)]

    results: list[dict] = []
    with ThreadPoolExecutor(4) as pool:
        for items in pool.map(run, [payload[k : k + 5] for k in range(0, len(payload), 5)]):
            results += items
    names = [*candidates, "REF"]
    agg: dict[str, dict] = {n: {"meaning": [], "fluency": [], "errors": []} for n in names}
    for item in results:
        plan = plans.get(str(item.get("id")), {})
        for letter, sc in (item.get("scores") or {}).items():
            name = plan.get(letter)
            if not name or not isinstance(sc, dict):
                continue
            agg[name]["meaning"].append(float(sc.get("meaning", 0)))
            agg[name]["fluency"].append(float(sc.get("fluency", 0)))
            if sc.get("error"):
                agg[name]["errors"].append([item["id"], sc["error"]])
    summary = {
        n: {
            "meaning": round(statistics.mean(v["meaning"]), 2) if v["meaning"] else None,
            "fluency": round(statistics.mean(v["fluency"]), 2) if v["fluency"] else None,
            "meaning_le_3": sum(1 for x in v["meaning"] if x <= 3),
            "errors": v["errors"],
        }
        for n, v in agg.items()
    }
    return {"judged": len(results), "items": len(payload), "summary": summary, "plans": plans}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_ref = sub.add_parser("refset")
    p_ref.add_argument("chapter", type=Path, help="folder containing raw/ and ref/")
    p_ref.add_argument("-o", "--out", type=Path, required=True)
    p_snap = sub.add_parser("snapshot")
    p_snap.add_argument("chapter_raw", type=Path)
    p_snap.add_argument("-o", "--out", type=Path, required=True)
    p_judge = sub.add_parser("judge")
    p_judge.add_argument("refset", type=Path)
    p_judge.add_argument("candidates", type=Path, nargs="+", help="JSON files {region number: translation}")
    p_judge.add_argument("-o", "--out", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.cmd == "refset":
        rows = build_refset(args.chapter.resolve())
        args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(rows)} bubbles, {sum(1 for r in rows if not r['ref'].strip())} without reference text")
    elif args.cmd == "snapshot":
        data = snapshot(args.chapter_raw.resolve())
        args.out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        print(f"{len(data)} translations")
    else:
        base = deepseek_client()
        if base is None:
            print("set COMIC_DEEPSEEK_API_KEY", file=sys.stderr)
            return 2
        client = ChatClient(base=base.base, model="deepseek-reasoner", key=base.key, first_token=180, idle=90)
        candidates = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in args.candidates}
        report = judge(json.loads(args.refset.read_text(encoding="utf-8")), candidates, client)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"judged {report['judged']}/{report['items']}")
        for name, s in report["summary"].items():
            print(
                f"  {name:8s} meaning {s['meaning']}  fluency {s['fluency']}"
                f"  meaning<=3: {s['meaning_le_3']}  errors: {len(s['errors'])}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
