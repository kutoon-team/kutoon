"""Text-removal regression set: fixed hard cases from several works, scored by the style-free checks.

Every erase rule tuned on one work broke another (作品W3, 2026-11-07), so a change to
the clean step is only shipped after this set says nothing got worse.

  add       copy cases out of chapter folders (crops + one region each), so the set survives
            the chapters being deleted. Picks every region of a chapter (`--all`) or a spread
            over its styles (kind × plain/textured background).
  run       erase every case with the real pipeline, keep the results under runs/<label>/,
            score them (`inpaint.verify`) and compare with another run (`--against`).
  score     score the kept results again (after a change to the checks; no erasing).

    uv run python -m kutoon_engine.eval.clean_bench add  <set> <chapter>... [--all] [--per 6]
    uv run python -m kutoon_engine.eval.clean_bench run  <set> --label new --against base
    uv run python -m kutoon_engine.eval.clean_bench score <set> --label base

The set lives outside the repository (copyrighted pages): samples/bench/clean by convention.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import psutil
from PIL import Image, ImageDraw

from kutoon_engine.inpaint.clean import CONTEXT, GENERATIVE_MARGIN, SliceCanvas, _text_area, clean_chapter
from kutoon_engine.inpaint.masks import UNIFORM_STD, glyph_mask, lettering_mask_info
from kutoon_engine.inpaint.verify import Verdict, inspect
from kutoon_engine.schemas import ReviewRegion
from kutoon_engine.strip import build_layout
from kutoon_engine.translate.polish import is_sfx

log = logging.getLogger(__name__)

CASE_FILE = "case.json"
IMAGE_FILE = "page.png"
VIEW_MARGIN = 60  # px around the box in the comparison sheets
#: A result counts as worse than the reference run when, beyond a new problem, its stain rises by
#: this much (grey levels) or its smear by this much (0–1) — smear alone is only a hint.
STAIN_WORSE = 15.0
SMEAR_WORSE = 0.3


# -- the set -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    folder: Path
    region: ReviewRegion
    style: str
    source: str

    @property
    def name(self) -> str:
        return self.folder.name

    @property
    def box(self) -> tuple[int, int, int, int]:
        area = _text_area(self.region)
        assert area is not None
        x0, y0, x1, y1 = (round(v) for v in area)
        return x0, y0, x1, y1


def style_of(crop: np.ndarray, box: tuple[int, int, int, int], region: ReviewRegion) -> str:
    """Coarse style bucket used to spread the picked cases: kind × plain/textured background."""
    kind = "sfx" if is_sfx(region) else region.kind.value
    _, _, spread = glyph_mask(crop, box)
    return f"{kind}/{'plain' if spread <= UNIFORM_STD else 'textured'}"


def _shift(box, dx: int, dy: int):
    return None if box is None else [box[0] - dx, box[1] - dy, box[2] - dx, box[3] - dy]


def add(bench: Path, chapter: Path, every: bool, per_style: int, numbers: set[int] | None = None) -> int:
    """Copy cases out of `chapter` (needs its regions.json). Returns how many were added."""
    from kutoon_engine.review.store import RegionStore

    layout = build_layout(chapter)
    doc = RegionStore().load(layout)
    canvas = SliceCanvas(layout)
    picked: dict[str, list[tuple[ReviewRegion, np.ndarray, tuple[int, int], str]]] = {}
    for number, region in enumerate(doc.regions, 1):
        if numbers is not None and number not in numbers:  # the regions a person reported
            continue
        area = _text_area(region)
        if area is None:  # chapters only detected so far count too: the text is in the picture
            continue
        x0, y0, x1, y1 = (round(v) for v in area)
        m = max(int(max(x1 - x0, y1 - y0) * CONTEXT) + 8, GENERATIVE_MARGIN)
        cx0, cy0 = max(0, x0 - m), max(0, y0 - m)
        cx1, cy1 = min(layout.width, x1 + m), min(layout.height, y1 + m)
        crop = canvas.crop(cy0, cy1, cx0, cx1)
        style = style_of(crop, (x0 - cx0, y0 - cy0, x1 - cx0, y1 - cy0), region)
        picked.setdefault(style, []).append((region, crop, (cx0, cy0), style))

    chosen = []
    for items in picked.values():
        if every or numbers is not None or len(items) <= per_style:
            chosen.extend(items)
        else:  # evenly through the chapter
            step = len(items) / per_style
            chosen.extend(items[int(i * step)] for i in range(per_style))

    work = chapter.parent.name[:24].strip()
    added = 0
    for region, crop, (cx0, cy0), style in chosen:
        folder = bench / f"{work}__{chapter.name[:28].strip()}__{region.id[:12]}".replace("/", "_")
        if folder.exists():
            continue
        folder.mkdir(parents=True)
        Image.fromarray(crop).save(folder / IMAGE_FILE)
        moved = region.model_copy(
            update={
                "bubble_box": _shift(region.bubble_box, cx0, cy0),
                "text_box": _shift(region.text_box, cx0, cy0),
                "translation": region.translation or "译",
                "typeset": None,
            }
        )
        meta = {
            "source": f"{chapter.parent.name}/{chapter.name}",
            "style": style,
            "region": moved.model_dump(mode="json", by_alias=True),
        }
        (folder / CASE_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        added += 1
    return added


def load(bench: Path) -> list[Case]:
    cases = []
    for case_file in sorted(bench.glob(f"*/{CASE_FILE}")):
        meta = json.loads(case_file.read_text(encoding="utf-8"))
        region = ReviewRegion.model_validate(meta["region"])
        cases.append(Case(case_file.parent, region, meta["style"], meta["source"]))
    return cases


# -- running -------------------------------------------------------------------------------------


@dataclass
class Tools:
    lama: object
    eraser: object | None
    segmenter: object | None
    find: object | None


def tools(generative: bool = True) -> Tools:
    from kutoon_engine.assets.store import ModelStore
    from kutoon_engine.detect.rtdetr import RtDetrDetector
    from kutoon_engine.inpaint import generative as gen
    from kutoon_engine.inpaint import segment
    from kutoon_engine.inpaint.lama import LamaInpainter
    from kutoon_engine.inpaint.verify import detector_finder
    from kutoon_engine.review.service import DETECTOR_MODEL, DETECTOR_NORMALIZATION

    store = ModelStore()
    lama = LamaInpainter(store.require("lama-fp32", "lama.onnx"))
    eraser = gen.GenerativeEraser(store.path(gen.MODEL, "")) if generative else None
    segmenter = segment.TextSegmenter(store.path(segment.MODEL, "model.pt"))
    detector = RtDetrDetector(store.require(DETECTOR_MODEL, "detector.onnx"), normalization=DETECTOR_NORMALIZATION)
    return Tools(lama, eraser, segmenter, detector_finder(detector))


def erase(case: Case, t: Tools) -> np.ndarray:
    """The case's crop after the pipeline erased its region."""
    layout = build_layout(case.folder)
    canvas, _ = clean_chapter(
        layout,
        [case.region],
        lambda: t.lama,
        eraser_factory=(lambda: t.eraser) if t.eraser is not None else None,
        segmenter_factory=(lambda: t.segmenter) if t.segmenter is not None else None,
    )
    return canvas.crop(0, layout.height, 0, layout.width)


def framed(case: Case) -> tuple[int, int, int, int]:
    """The view window of a case (its box plus `VIEW_MARGIN`), in crop pixels."""
    x0, y0, x1, y1 = case.box
    return max(0, x0 - VIEW_MARGIN), max(0, y0 - VIEW_MARGIN), x1 + VIEW_MARGIN, y1 + VIEW_MARGIN


def score(case: Case, after_view: np.ndarray, t: Tools) -> Verdict:
    """Scores of a result, on the view window (what runs keep): rescoring needs no new erase."""
    page = np.asarray(Image.open(case.folder / IMAGE_FILE).convert("RGB"))
    before = view(page, case.box)
    vx0, vy0, _, _ = framed(case)
    x0, y0, x1, y1 = case.box
    box = (x0 - vx0, y0 - vy0, x1 - vx0, y1 - vy0)
    hint, _ = lettering_mask_info(before, box)
    return inspect(before, after_view, box, t.segmenter.probability if t.segmenter else None, t.find, hint)


def view(image: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    x0, y0, x1, y1 = box
    h, w = image.shape[:2]
    return image[
        max(0, y0 - VIEW_MARGIN) : min(h, y1 + VIEW_MARGIN), max(0, x0 - VIEW_MARGIN) : min(w, x1 + VIEW_MARGIN)
    ]


def compare(now: dict, ref: dict) -> tuple[list[str], list[str]]:
    """(worse, better) reasons of a case's scores against the reference run's."""
    worse, better = [], []
    for p in now["problems"]:
        if p not in ref["problems"]:
            worse.append(p)
    for p in ref["problems"]:
        if p not in now["problems"]:
            better.append(p)
    v, r = now["scores"], ref["scores"]
    if v["stain"] > r["stain"] + STAIN_WORSE:
        worse.append(f"stain {r['stain']:.0f}→{v['stain']:.0f}")
    elif v["stain"] < r["stain"] - STAIN_WORSE:
        better.append(f"stain {r['stain']:.0f}→{v['stain']:.0f}")
    if v["smear"] > r["smear"] + SMEAR_WORSE:
        worse.append(f"smear {r['smear']:.2f}→{v['smear']:.2f}")
    elif v["smear"] < r["smear"] - SMEAR_WORSE:
        better.append(f"smear {r['smear']:.2f}→{v['smear']:.2f}")
    return worse, better


def _row(images: list[np.ndarray], caption: str, height: int = 200) -> Image.Image:
    tiles = []
    for im in images:
        tile = Image.fromarray(im)
        s = height / tile.height
        tiles.append(tile.resize((max(1, int(tile.width * s)), height)))
    row = Image.new("RGB", (sum(t.width for t in tiles) + 4 * len(tiles), height + 16), "white")
    x = 0
    for tile in tiles:
        row.paste(tile, (x, 16))
        x += tile.width + 4
    ImageDraw.Draw(row).text((3, 2), caption, fill="black")
    return row


def _sheets(rows: list[Image.Image], path: Path, per: int = 12) -> list[Path]:
    out = []
    for i in range(0, len(rows), per):
        part = rows[i : i + per]
        sheet = Image.new("RGB", (max(r.width for r in part), sum(r.height for r in part)), "white")
        y = 0
        for r in part:
            sheet.paste(r, (0, y))
            y += r.height
        target = path.with_name(f"{path.stem}{i // per}{path.suffix}")
        sheet.save(target)
        out.append(target)
    return out


def _peak_memory() -> int:
    """Peak resident memory of this process, in bytes."""
    if sys.platform == "win32":
        return psutil.Process().memory_info().peak_wset
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024  # Linux reports KiB


def run(bench: Path, label: str, against: str | None, generative: bool, only: str | None, resume: bool = False) -> dict:
    """Erase every case, keep the results (view windows) under runs/<label>/, then `assess`."""
    cases = [c for c in load(bench) if only is None or only in c.name or only in c.style]
    out = bench / "runs" / label
    out.mkdir(parents=True, exist_ok=True)
    t = tools(generative)
    seconds: dict[str, float] = {}
    for i, case in enumerate(cases, 1):
        if resume and (out / f"{case.name}.png").exists():  # kept from an interrupted run
            continue
        t0 = time.perf_counter()
        Image.fromarray(view(erase(case, t), case.box)).save(out / f"{case.name}.png")
        seconds[case.name] = round(time.perf_counter() - t0, 1)
        peak = _peak_memory() / 2**30
        print(f"[{i}/{len(cases)}] {case.name} {seconds[case.name]}s peak {peak:.1f} GB", file=sys.stderr, flush=True)
    return assess(bench, label, against, cases, t, seconds)


def assess(
    bench: Path, label: str, against: str | None, cases: list[Case], t: Tools, seconds: dict[str, float] | None = None
) -> dict:
    """Score the kept results of run `label`, write its report and sheets, compare with `against`."""
    out = bench / "runs" / label
    if seconds is None:  # rescoring: keep the erase times of the run
        old = out / "report.json"
        prev = json.loads(old.read_text(encoding="utf-8"))["results"] if old.exists() else {}
        seconds = {n: r.get("seconds", 0.0) for n, r in prev.items()}
    cases = [c for c in cases if (out / f"{c.name}.png").exists()]
    results: dict[str, dict] = {}
    for case in cases:
        verdict = score(case, np.asarray(Image.open(out / f"{case.name}.png").convert("RGB")), t)
        results[case.name] = {
            "style": case.style,
            "source": case.source,
            "problems": verdict.problems(),
            "scores": verdict.as_dict(),
            "seconds": seconds.get(case.name, 0.0),
        }
    report: dict = {
        "label": label,
        "cases": len(cases),
        "seconds": round(sum(seconds.values())),
        "problems": {p: sorted(n for n, r in results.items() if p in r["problems"]) for p in ("text_left", "blob")},
        "results": results,
    }

    rows = []
    for case in cases:
        r = results[case.name]
        original = view(np.asarray(Image.open(case.folder / IMAGE_FILE).convert("RGB")), case.box)
        caption = f"{case.name}  {case.style}  {r['problems'] or 'ok'}"
        rows.append(_row([original, np.asarray(Image.open(out / f"{case.name}.png"))], caption))
    report["sheets"] = [str(p) for p in _sheets(rows, out / "all.png")]

    if against:
        ref_dir = bench / "runs" / against
        ref = json.loads((ref_dir / "report.json").read_text(encoding="utf-8"))["results"]
        worse, better, rows = {}, {}, []
        for case in cases:
            if case.name not in ref:
                continue
            w, b = compare(results[case.name], ref[case.name])
            if w:
                worse[case.name] = w
            if b:
                better[case.name] = b
            if w or b:
                original = view(np.asarray(Image.open(case.folder / IMAGE_FILE).convert("RGB")), case.box)
                images = [original, np.asarray(Image.open(ref_dir / f"{case.name}.png").convert("RGB"))]
                images.append(np.asarray(Image.open(out / f"{case.name}.png").convert("RGB")))
                rows.append(_row(images, f"{case.name}  original | {against} | {label}   worse: {w}  better: {b}"))
        report["against"] = against
        report["worse"] = worse
        report["better"] = better
        report["diff_sheets"] = [str(p) for p in _sheets(rows, out / f"vs_{against}.png")] if rows else []

    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("add", help="copy cases out of chapter folders")
    a.add_argument("bench", type=Path)
    a.add_argument("chapters", type=Path, nargs="+")
    a.add_argument("--all", action="store_true", help="every region, not a spread over styles")
    a.add_argument("--per", type=int, default=6, help="cases per style bucket and chapter")
    a.add_argument("--regions", help="only these region numbers (as the app lists them), e.g. 3,87,159")
    r = sub.add_parser("run", help="erase and score every case")
    r.add_argument("bench", type=Path)
    r.add_argument("--label", required=True)
    r.add_argument("--against", help="label of an earlier run to compare with")
    r.add_argument("--no-generative", action="store_true")
    r.add_argument("--only", help="cases whose name or style contains this")
    r.add_argument("--resume", action="store_true", help="keep the results an interrupted run already saved")
    s = sub.add_parser("score", help="re-score the kept results of a run (after changing the checks)")
    s.add_argument("bench", type=Path)
    s.add_argument("--label", required=True)
    s.add_argument("--against")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)

    bench = args.bench.expanduser().resolve()
    if args.command == "add":
        for chapter in args.chapters:
            numbers = {int(x) for x in args.regions.split(",")} if args.regions else None
            n = add(bench, chapter.expanduser().resolve(), args.all, args.per, numbers)
            print(f"{chapter.name}: {n} cases", file=sys.stderr)
        print(f"set: {len(load(bench))} cases", file=sys.stderr)
        return 0
    if args.command == "score":
        report = assess(bench, args.label, args.against, load(bench), tools(generative=False))
    else:
        report = run(bench, args.label, args.against, not args.no_generative, args.only, args.resume)
    print(json.dumps({k: report[k] for k in ("label", "cases", "seconds", "problems")}, ensure_ascii=False, indent=1))
    if args.against:
        print(json.dumps({"worse": report["worse"], "better": report["better"]}, ensure_ascii=False, indent=1))
        return 1 if report["worse"] else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
