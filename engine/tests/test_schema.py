import json
from pathlib import Path

import pytest

from kutoon_engine import schema_export
from kutoon_engine.schemas import EXPORTED_MODELS

SAMPLES = schema_export.DEFAULT_OUT / "samples"


def test_exported_schema_is_up_to_date() -> None:
    assert schema_export.main(["--check"]) == 0, "run: uv run python -m kutoon_engine.schema_export"


@pytest.mark.parametrize("stem", sorted(EXPORTED_MODELS))
def test_sample_round_trips(stem: str) -> None:
    """The same sample files are decoded by the Swift tests: this guards both sides against drift."""
    sample_path: Path = SAMPLES / f"{stem}.sample.json"
    raw = json.loads(sample_path.read_text(encoding="utf-8"))
    model = EXPORTED_MODELS[stem].model_validate(raw)
    assert model.model_dump(by_alias=True, mode="json") == raw
