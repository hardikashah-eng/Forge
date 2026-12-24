"""A pricing table's ``as_of`` may be written as a bare YAML date, not only a quoted string."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from forge import meter

_MODELS = "models:\n  claude-:\n    input: 3\n    output: 15\n"


def _table(tmp_path: Path, as_of: str) -> Path:
    path = tmp_path / "prices.yaml"
    path.write_text(f"as_of: {as_of}\n{_MODELS}", encoding="utf-8")
    return path


def test_unquoted_date_loads_as_iso_string(tmp_path: Path) -> None:
    pricing = meter.load_pricing(_table(tmp_path, "2026-12-18"))
    assert pricing.as_of == "2026-12-18"


def test_unquoted_timestamp_loads_as_iso_string(tmp_path: Path) -> None:
    pricing = meter.load_pricing(_table(tmp_path, "2026-12-18 09:30:00"))
    assert pricing.as_of == "2026-12-18T09:30:00"


def test_effort_records_the_date_as_a_string(tmp_path: Path) -> None:
    pricing = meter.load_pricing(_table(tmp_path, "2026-12-18"))
    m = meter.Meter()
    m.record("claude-x", {"input": 1_000_000, "output": 0, "cache_read": 0, "cache_write": 0})
    out = meter.effort(m, 0, 1, pricing)
    assert out.pricing_as_of == "2026-12-18"
    assert out.model_dump(mode="json")["pricing_as_of"] == "2026-12-18"


def test_quoted_date_is_unchanged(tmp_path: Path) -> None:
    assert meter.load_pricing(_table(tmp_path, "'2026-12-18'")).as_of == "2026-12-18"


def test_a_number_is_still_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        meter.load_pricing(_table(tmp_path, "20261218"))
