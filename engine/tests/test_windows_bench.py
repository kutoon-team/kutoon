"""The Windows benchmark's metrics, report and stage runner (no models: llama stages are skipped)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from kutoon_engine.eval import windows_bench as wb


def test_metrics_compare_letters_not_spacing_or_ellipsis_style() -> None:
    assert wb.cer("괜찮을 것… 같아.", "괜찮을 것...같아") == 0
    assert wb.cer("하아", "") == 1
    assert 0 < wb.cer("문질", "문멜") < 1
    assert wb.jamo_similarity("쭈욱", "꾸욱") >= 0.8  # one letter off counts as nearly right
    assert wb.jamo_similarity("쭈욱", "쭈욱") == 1


def test_llama_backend_follows_the_driver(monkeypatch) -> None:
    from kutoon_engine.runtime import llama

    monkeypatch.setattr(llama.sys, "platform", "win32")
    for cuda, backend in (((13, 5), "cuda-13.5"), ((12, 8), "cuda-12.4"), ((11, 8), "vulkan"), (None, "vulkan")):
        monkeypatch.setattr(llama, "driver_cuda_version", lambda cuda=cuda: cuda)
        llama.backend.cache_clear()  # detected once per process
        assert llama.backend() == backend
    llama.backend.cache_clear()
    assert all(len(sha) == 64 for assets in llama.LLAMA_ASSETS.values() for _, sha in assets)


def test_run_writes_report_and_summary(tmp_path: Path) -> None:
    pack = tmp_path / "bench.zip"
    manifest = {"version": wb.PACK_VERSION, "chapter": "第01话", "dialogue": [], "sfx": [], "draft": [], "redraw": []}
    with zipfile.ZipFile(pack, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    report = wb.run(pack, tmp_path / "out", ("hw", "hand", "llm"), None, ())
    assert report["hw"]["recommendation"]["tier"] in ("high", "standard", "light")
    assert "error" in report["hand"] and "error" in report["llm"]  # no llama-server: reported, not raised
    text = (tmp_path / "out" / "report.md").read_text(encoding="utf-8")
    assert "推荐档位" in text and "手写拟声词" in text
    saved = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert saved["chapter"] == "第01话"
