"""Write THIRD_PARTY_NOTICES.md from the model lock and the installed engine packages.

    uv run python -m kutoon_engine.assets.notices          # rewrite the file
    uv run python -m kutoon_engine.assets.notices --check  # exit 1 if it is stale (CI)

Packages are those of the environment it runs in (macOS for the official build); the Windows-only
ones are listed by name from the lock file's markers.
"""

from __future__ import annotations

import argparse
import sys
from importlib import metadata
from pathlib import Path

from kutoon_engine.assets.store import load_lock
from kutoon_engine.runtime.llama import LLAMA_BUILD

OUT = Path(__file__).resolve().parents[4] / "THIRD_PARTY_NOTICES.md"


def _license(dist: metadata.Distribution) -> str:
    meta = dist.metadata
    expression = meta.get("License-Expression")
    if expression:
        return expression
    classifiers = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return ", ".join(classifiers)
    text = (meta.get("License") or "").strip().splitlines()
    return text[0][:80] if text and text[0] else "see package"


def _runtime_dependencies() -> dict[str, metadata.Distribution]:
    """What the engine needs at run time (its requirements, transitively), not the dev tools."""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    found: dict[str, metadata.Distribution] = {}
    todo = [Requirement(r) for r in metadata.requires("kutoon-engine") or []]
    while todo:
        req = todo.pop()
        if req.marker is not None and not req.marker.evaluate({"extra": ""}):
            continue  # another platform, or an optional extra
        key = canonicalize_name(req.name)
        if key in {canonicalize_name(n) for n in found}:
            continue
        try:
            dist = metadata.distribution(req.name)
        except metadata.PackageNotFoundError:
            continue
        found[dist.metadata["Name"]] = dist
        todo += [Requirement(r) for r in dist.requires or []]
    return found


def render() -> str:
    lines = [
        "# Third-party notices / 第三方声明",
        "",
        "Kutoon is licensed under AGPL-3.0. It uses the following third-party components under their own licenses.",
        "",
        "## Models / 模型",
        "",
        "Downloaded on request from the sources below (checksums pinned in `engine/src/kutoon_engine/assets/"
        "models.lock.json`); none is bundled.",
        "",
        "| Component | License | Source |",
        "|---|---|---|",
    ]
    for spec in load_lock().values():
        where = "" if not spec.platforms else f"（{', '.join(spec.platforms)}）"
        lines.append(f"| {spec.title or spec.name}{where} | {spec.license} | {spec.source} |")
    lines += [
        "",
        "## Runtime / 运行时",
        "",
        "| Component | License | Source |",
        "|---|---|---|",
        f"| llama.cpp {LLAMA_BUILD} (llama-server; downloaded with a model that needs it) | MIT | "
        "https://github.com/ggml-org/llama.cpp |",
        "",
        "## Fonts / 字体",
        "",
        "No fonts are bundled. Open fonts (SIL OFL 1.1) are downloaded on request from their official releases: "
        "LXGW Yozai, LXGW Xiaolai (kose-font), Long Cang, Zhi Mang Xing, Ma Shan Zheng, Liu Jian Mao Cao. "
        "Other fonts are imported by the user.",
        "",
        "## Python packages (engine) / Python 依赖",
        "",
        "| Package | Version | License |",
        "|---|---|---|",
    ]
    seen = _runtime_dependencies()
    for name in sorted(seen, key=str.lower):
        lines.append(f"| {name} | {seen[name].version} | {_license(seen[name])} |")
    lines += [
        "",
        "Windows only: winrt-runtime and the winrt-Windows.* projections (MIT).",
        "",
        "## macOS app (Swift)",
        "",
        "Apple system frameworks only (SwiftUI, CoreText, Vision, Security); no third-party Swift packages.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kutoon_engine.assets.notices")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print("THIRD_PARTY_NOTICES.md is stale: run python -m kutoon_engine.assets.notices", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
