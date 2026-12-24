"""Name the file and line when ``forge calibrate`` or ``forge proof-report`` can't read a row.

Both commands read ``backtest.jsonl`` files, and a missing file, a directory, a file that
isn't UTF-8 or a line that isn't a backtest row used to end in a Python traceback (exit 1)
that named neither the file nor the line. This module runs **before** theirs (command
modules run in name order, and ``backtest_rows`` sorts before ``calibrate`` and ``proof``),
calls their own ``run`` and, when that raises what a loader raises on a bad input
(``OSError``, pydantic's ``ValidationError`` or ``UnicodeDecodeError``), looks for the first
input that can't be read. When it finds one it prints ``forge: <file>:<line>: …``
and exits 2, like the commands' other input errors. When every input reads, the error came
from somewhere else and is raised unchanged, so a real bug is never hidden behind an
input message.

It wraps the commands instead of editing their loaders, so it holds whichever loader they
use (their own, or ``proof.load``), including one that skips a partly written last line:
that line raises nothing there, so nothing is reported.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from forge.backtest import Row
from forge.commands import calibrate as calibrate_command
from forge.commands import proof as proof_command

_GUARDED: dict[str, Callable[[argparse.Namespace], int | None]] = {
    "calibrate": calibrate_command.run,
    "proof-report": proof_command.run,
}


def _problem(error: ValidationError) -> str:
    """The first thing wrong with a row, e.g. ``positive_any: Field required``."""
    errors = error.errors()
    first = errors[0]
    where = ".".join(str(part) for part in first.get("loc", ()))
    text = f"{where}: {first['msg']}" if where else str(first["msg"])
    more = len(errors) - 1
    return text + (f" (and {more} more)" if more else "")


_TAIL = " (the file's last line, with no newline after it: was the replay interrupted?)"


def _row_problem(raw: bytes) -> str | None:
    """What stops one line from reading as a backtest row; None if it reads (or is blank)."""
    if not raw.strip():
        return None
    try:
        line = raw.decode("utf-8")
    except UnicodeDecodeError:
        return "not UTF-8 text"
    try:
        Row.model_validate_json(line)
    except ValidationError as exc:
        return f"not a backtest row: {_problem(exc)}"
    return None


def first_unreadable(paths: list[Path]) -> str | None:
    """The first input in ``paths`` that can't be read as backtest rows, as
    ``<file>: …`` or ``<file>:<line>: …``; None when every file and row reads.

    Files are checked in the order given and lines in file order, as the commands read
    them, so this names the input that stopped them. Lines end at ``\\n`` (as the writers
    end them) and count from 1; blank lines are skipped, as the loaders skip them."""
    for path in paths:
        try:
            data = path.read_bytes()
        except OSError as exc:
            return f"{path}: cannot read the rows: {exc.strerror or exc}"
        lines = data.split(b"\n")
        for number, raw in enumerate(lines, start=1):
            problem = _row_problem(raw)
            if problem is not None:
                # no newline after it: the writer may have been stopped mid-row
                tail = _TAIL if number == len(lines) else ""
                return f"{path}:{number}: {problem}{tail}"
    return None


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge calibrate`` or ``forge proof-report`` with their input errors reported
    as ``forge: <file>:<line>: …`` and exit 2; None for other commands."""
    command = _GUARDED.get(args.command)
    if command is None:
        return None
    try:
        return command(args)
    except (OSError, ValidationError, UnicodeDecodeError):
        found = first_unreadable(list(args.rows))
        if found is None:
            raise
        print(f"forge: {found}", file=sys.stderr)
        return 2
