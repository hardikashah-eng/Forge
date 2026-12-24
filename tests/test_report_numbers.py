"""Numbers in the explain table and scorecard read as plain decimals, never as 1.23e+03."""

from __future__ import annotations

import pytest

from forge import report
from forge.dimensions import DimensionResult, Signal


def _scope(raw: float, normalized: float = 0.0) -> DimensionResult:
    size = Signal(id="size", label="PR size vs typical", raw=raw, good=1.0, bad=3.0,
                  weight=0.25, normalized=normalized, points=25.0)  # fmt: skip
    return DimensionResult(id="scope", title="Scope", direction="higher_is_better", score=75,
                           signals=[size])  # fmt: skip


def _size_row(text: str) -> str:
    return next(line for line in text.splitlines() if line.startswith("| PR size vs typical"))


def test_large_size_ratio_is_not_scientific() -> None:
    row = _size_row(report.explain_markdown(_scope(1234.5)))
    assert "e+" not in row
    assert "| 1234 |" in row or "| 1235 |" in row


def test_ratio_that_rounds_up_to_1000_is_not_scientific() -> None:
    row = _size_row(report.explain_markdown(_scope(999.96)))
    assert "| 1000 |" in row
    assert "e+" not in row


def test_tiny_normalized_value_is_not_scientific() -> None:
    row = _size_row(report.explain_markdown(_scope(2.5, normalized=0.00001234)))
    assert "| 0.0000123 |" in row
    assert "e-" not in row


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (None, "—"),
        (2.0, "2"),
        (0.5, "0.5"),
        (0.123456, "0.123"),
        (12.345, "12.3"),
        (123.456, "123"),
        (1234.5, "1234"),
        (-1500.25, "-1500"),
        (12345.67, "12346"),
        (0.00005, "0.00005"),
        (-0.0000123456, "-0.0000123"),
    ],
)
def test_fmt_never_uses_exponents(value: float | None, shown: str) -> None:
    assert report._fmt(value) == shown
