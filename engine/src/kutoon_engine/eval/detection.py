"""Evaluate region detectors on a chapter that has a reference scanlation.

    uv run python -m kutoon_engine.eval.detection <chapter dir with raw/ and ref/> -o <out dir>

Runs every (model, normalization) variant over the raw strip, scores text
detections against ground truth derived from the scanlation (see
`eval.reference`) across score thresholds, and writes:
  <out>/report.json          metrics per variant and threshold
  <out>/<variant>.dets.json  cached raw detections (re-used on the next run)
  <out>/<variant>/slice_NN.jpg  half-size slices with GT (yellow) and post-filtered detections
                              (blue = bubble, green = text in bubble, red = free text)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from kutoon_engine.assets import ModelStore
from kutoon_engine.detect import Detection, RegionClass, RtDetrDetector, TilingConfig, detect_strip, postfilter
from kutoon_engine.detect.regions import Box, intersection
from kutoon_engine.eval.reference import build_reference
from kutoon_engine.strip import StripReader, build_layout

VARIANTS: dict[str, tuple[str, str]] = {
    "fp32-none": ("ctbd-rtdetr-v2", "none"),
    "fp32-imagenet": ("ctbd-rtdetr-v2", "imagenet"),
    "v4int8-none": ("ctbd-v4-s-int8", "none"),
    "v4int8-imagenet": ("ctbd-v4-s-int8", "imagenet"),
}
THRESHOLDS = (0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5)
COLORS = {
    RegionClass.BUBBLE: (40, 120, 255),
    RegionClass.TEXT_BUBBLE: (0, 200, 80),
    RegionClass.TEXT_FREE: (255, 40, 40),
}
GT_COLOR = (255, 210, 0)
TEXT_CLASSES = (RegionClass.TEXT_BUBBLE, RegionClass.TEXT_FREE)


@dataclass
class Metrics:
    threshold: float
    gt: int
    gt_hit: int
    recall: float
    text_dets: int
    text_dets_matched: int
    precision: float
    bubbles: int
    by_class: dict[str, int]


def _in_bands(box: Box, bands: list[tuple[int, int]]) -> bool:
    cy = (box[1] + box[3]) / 2
    return any(y0 <= cy < y1 for y0, y1 in bands)


def score(dets: list[Detection], gt: list[Box], unreliable: list[tuple[int, int]], threshold: float) -> Metrics:
    gt = [g for g in gt if not _in_bands(g, unreliable)]
    kept = [d for d in dets if d.score >= threshold and not _in_bands(d.box, unreliable)]
    text = [d for d in kept if d.label in TEXT_CLASSES]

    def gt_area(g: Box) -> float:
        return max(1.0, (g[2] - g[0]) * (g[3] - g[1]))

    # A GT block counts as found when text detections cover >= 30% of it.
    hit = sum(1 for g in gt if sum(intersection(g, d.box) for d in text) / gt_area(g) >= 0.3)
    # A text detection is matched when it overlaps any GT block by >= 10% of the smaller box.
    matched = sum(1 for d in text if any(intersection(g, d.box) / max(1.0, min(gt_area(g), d.area)) >= 0.1 for g in gt))
    by_class = {c.name.lower(): sum(1 for d in kept if d.label == c) for c in RegionClass}
    return Metrics(
        threshold=threshold,
        gt=len(gt),
        gt_hit=hit,
        recall=round(hit / len(gt), 3) if gt else 0.0,
        text_dets=len(text),
        text_dets_matched=matched,
        precision=round(matched / len(text), 3) if text else 0.0,
        bubbles=by_class["bubble"],
        by_class=by_class,
    )


def _dets_to_json(dets: list[Detection]) -> list[dict]:
    return [{"label": int(d.label), "score": round(d.score, 4), "box": [round(v, 1) for v in d.box]} for d in dets]


def _dets_from_json(raw: list[dict]) -> list[Detection]:
    return [Detection(label=RegionClass(d["label"]), score=d["score"], box=tuple(d["box"])) for d in raw]


def draw_slices(
    reader: StripReader, dets: list[Detection], gt: list[Box], threshold: float, out: Path, scale: float = 0.5
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for s in reader.layout.slices:
        y0, y1 = s.offset_y, s.offset_y + s.strip_height
        image = reader.crop(y0, y1)
        draw = ImageDraw.Draw(image)
        for g in gt:
            if g[3] > y0 and g[1] < y1:
                draw.rectangle([g[0], g[1] - y0, g[2], g[3] - y0], outline=GT_COLOR, width=6)
        for d in dets:
            if d.score < threshold or not (d.box[3] > y0 and d.box[1] < y1):
                continue
            x0, by0, x1, by1 = d.box
            draw.rectangle([x0, by0 - y0, x1, by1 - y0], outline=COLORS[d.label], width=4)
            draw.text((x0 + 6, by0 - y0 + 4), f"{d.label.name[:6].lower()} {d.score:.2f}", fill=COLORS[d.label])
        size = (round(image.width * scale), round(image.height * scale))
        image.resize(size, Image.Resampling.BILINEAR).save(out / f"slice_{s.index + 1:02d}.jpg", quality=82)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("chapter", type=Path, help="folder containing raw/ and ref/")
    parser.add_argument("-o", "--out", type=Path, required=True)
    parser.add_argument("--variants", nargs="*", default=list(VARIANTS), choices=list(VARIANTS))
    parser.add_argument("--draw", help="variant to draw debug slices for (default: best F1)")
    parser.add_argument("--draw-threshold", type=float)
    parser.add_argument("--overlap", type=float, default=0.5)
    args = parser.parse_args(argv)

    chapter = args.chapter.expanduser().resolve()
    out = args.out.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    raw = StripReader(build_layout(chapter / "raw"))
    ref = StripReader(build_layout(chapter / "ref"))

    t0 = time.perf_counter()
    reference = build_reference(raw, ref)
    print(
        f"ground truth: {len(reference.regions)} regions, {len(reference.unreliable)} unreliable bands "
        f"({time.perf_counter() - t0:.1f}s)",
        file=sys.stderr,
    )

    store = ModelStore()
    report: dict[str, dict] = {"ground_truth": {"regions": len(reference.regions), "unreliable": reference.unreliable}}
    all_dets: dict[str, list[Detection]] = {}
    for name in args.variants:
        model, normalization = VARIANTS[name]
        cache = out / f"{name}.dets.json"
        if cache.exists():
            dets = _dets_from_json(json.loads(cache.read_text(encoding="utf-8")))
            seconds = None
        else:
            detector = RtDetrDetector(store.require(model, "detector.onnx"), normalization=normalization)
            t0 = time.perf_counter()
            dets = detect_strip(raw, detector, TilingConfig(overlap=args.overlap))
            seconds = round(time.perf_counter() - t0, 1)
            cache.write_text(json.dumps(_dets_to_json(dets)), encoding="utf-8")
        all_dets[name] = dets
        metrics = [score(dets, reference.regions, reference.unreliable, t) for t in THRESHOLDS]
        best = max(metrics, key=lambda m: 2 * m.recall * m.precision / max(1e-9, m.recall + m.precision))
        filtered = postfilter(dets, raw)
        post = score(filtered, reference.regions, reference.unreliable, 0.0)
        report[name] = {
            "seconds": seconds,
            "best_threshold": best.threshold,
            "metrics": [asdict(m) for m in metrics],
            "postfiltered": asdict(post),
        }
        print(f"\n{name}  ({seconds if seconds is not None else 'cached'} s)", file=sys.stderr)
        print("  thr   recall  precision  text_dets  bubbles", file=sys.stderr)
        for m in metrics:
            print(f"  {m.threshold:<5} {m.recall:<7} {m.precision:<10} {m.text_dets:<10} {m.bubbles}", file=sys.stderr)
        print(f"  post  {post.recall:<7} {post.precision:<10} {post.text_dets:<10} {post.bubbles}", file=sys.stderr)

    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    def f1(name: str) -> float:
        m = next(x for x in report[name]["metrics"] if x["threshold"] == report[name]["best_threshold"])
        return 2 * m["recall"] * m["precision"] / max(1e-9, m["recall"] + m["precision"])

    draw = args.draw or max(args.variants, key=f1)
    if args.draw_threshold is not None:
        draw_slices(raw, all_dets[draw], reference.regions, args.draw_threshold, out / draw)
        print(f"\ndebug slices: {out / draw} (threshold {args.draw_threshold})", file=sys.stderr)
    else:
        # Default: what the pipeline would actually keep (per-class thresholds + post-filter rules).
        draw_slices(raw, postfilter(all_dets[draw], raw), reference.regions, 0.0, out / draw)
        print(f"\ndebug slices: {out / draw} (post-filtered)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
