"""The backtest report's "Labelled PRs" table keeps one row per PR whatever its title says."""

from __future__ import annotations

from forge import backtest
from forge.backtest import Row


def _row(title: str, labels: list[str] | None = None) -> Row:
    return Row(
        sha="a" * 12,
        pr="#7",
        title=title,
        lines_changed=10,
        files_changed=1,
        churn=0,
        gate="review",
        fingerprint="",
        positive=True,
        positive_any=True,
        labels=labels if labels is not None else ["L1 reverted by bbbbbbbbbbbb after 2d"],
    )


def _labelled_rows(rows: list[Row]) -> list[str]:
    text = backtest.report(rows, backtest.metrics(rows), "t")
    table = text[text.index("## Labelled PRs") :].splitlines()
    return [line for line in table if line.startswith("| #")]


def _cells(line: str) -> list[str]:
    """Cells as GitHub splits them: on ``|`` not escaped by a backslash."""
    out, cell, i = [], "", 1
    while i < len(line):
        if line[i] == "\\" and line[i + 1 : i + 2] == "|":
            cell += "\\|"
            i += 2
            continue
        if line[i] == "|":
            out.append(cell.strip())
            cell = ""
        else:
            cell += line[i]
        i += 1
    return out


def test_pipe_in_title_stays_in_its_cell() -> None:
    (line,) = _labelled_rows([_row("Support a | b in filters")])
    cells = _cells(line)
    assert len(cells) == 5
    assert cells[4] == "Support a \\| b in filters"


def test_title_with_several_pipes() -> None:
    (line,) = _labelled_rows([_row("x|y|z")])
    assert _cells(line)[4] == "x\\|y\\|z"
    assert len(_cells(line)) == 5


def test_line_break_in_title_stays_on_one_row() -> None:
    rows = _labelled_rows([_row("first line\nsecond line")])
    assert len(rows) == 1
    assert _cells(rows[0])[4] == "first line second line"


def test_pipe_in_label_stays_in_its_cell() -> None:
    (line,) = _labelled_rows([_row("plain", ["L2 regression-linked by a|b after 1d"])])
    cells = _cells(line)
    assert len(cells) == 5
    assert cells[3] == "L2 regression-linked by a\\|b after 1d"


def test_plain_title_unchanged() -> None:
    (line,) = _labelled_rows([_row("Fix the parser")])
    assert line == (
        "| #7 | `aaaaaaaaaaaa` | review | L1 reverted by bbbbbbbbbbbb after 2d | Fix the parser |"
    )
