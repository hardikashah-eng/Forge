"""Reading and resuming ``backtest.jsonl`` files that a killed replay left half written.

``forge replay`` appends one row per line and flushes after each, so a replay that is
killed (a CI job's timeout, Ctrl-C, a full disk) can leave the file's last line partly
written: no trailing newline and not valid JSON. The proof workflow uploads a timed-out
shard's file and pools it, so that one line used to crash ``forge proof-report`` and
``forge proof-coverage``, and a resumed ``forge replay`` crashed before scoring anything.

Only the **last** line, and only when it has **no trailing newline**, counts as partly
written; any other line that doesn't parse is real damage and still raises. Lines end at
``\\n`` only, as the writers end them (``str.splitlines`` would also split a title holding
U+2028 or a form feed).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from forge.backtest import Row


@dataclass(frozen=True)
class RowFile:
    rows: list[Row]
    partial_tail: bool  # the last line was partly written and was skipped


def _split(data: bytes) -> tuple[list[bytes], bytes]:
    """Complete lines (newline-terminated) and the unterminated tail ('' when none)."""
    *lines, tail = data.split(b"\n")
    return lines, tail


def _parse_tail(tail: bytes) -> Row | None:
    """The tail's row, or None when it is partly written (doesn't decode or parse)."""
    try:
        return Row.model_validate_json(tail.decode("utf-8"))
    except (UnicodeDecodeError, ValidationError):
        return None


def read(path: Path) -> RowFile:
    """Every row in ``path`` in file order, skipping a partly written last line.

    A last line without a newline that still parses (the writer was stopped between the
    row and its newline) is kept. Blank lines are ignored."""
    lines, tail = _split(path.read_bytes())
    rows = [Row.model_validate_json(line.decode("utf-8")) for line in lines if line.strip()]
    if not tail.strip():
        return RowFile(rows, partial_tail=False)
    row = _parse_tail(tail)
    if row is None:
        return RowFile(rows, partial_tail=True)
    return RowFile([*rows, row], partial_tail=False)


def mend(path: Path) -> bool:
    """Make ``path`` safe to append rows to; True when a partly written last line was cut.

    A partly written last line is truncated away (its PR is scored again); a complete last
    row that lacks its newline gets one. Without this, the next appended row would be glued
    onto that line and the file would no longer load. A missing file is left alone."""
    if not path.is_file():
        return False
    data = path.read_bytes()
    _, tail = _split(data)
    if not tail:
        return False
    if _parse_tail(tail) is None and tail.strip():
        with path.open("r+b") as fh:
            fh.truncate(len(data) - len(tail))
        return True
    with path.open("ab") as fh:
        fh.write(b"\n")
    return False
