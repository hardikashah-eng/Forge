"""Cross-check a test run's report against things the report can't control.

A runner's report is written inside the sandbox, so the code under test can reach it.
Forge therefore compares it with what it observes from outside: how the test command
exited, what kind of file the report is, whether it changed while being read, and which
tests the source says exist. A report that contradicts them is not evidence of a pass.

This raises the cost of forging a result; it doesn't make it impossible. Code that writes
a complete, plausible report *and* makes the command exit 0 still gets through (see
``docs/evidence-crosscheck.md``).
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

Code = Literal[
    "timed-out", "killed", "exit-without-failure", "failure-without-exit",
    "report-not-a-file", "report-unreadable", "report-changed",
]  # fmt: skip

TIMEOUT_EXIT = 124  # what Sandbox.run returns when the time limit is reached

# Don't follow a link, and don't wait for a writer if the path is a pipe. Both flags are
# POSIX. Windows has neither, and no named pipes in the file system to block on.
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


class Problem(BaseModel):
    """One way a run's report disagrees with what Forge observed."""

    code: Code
    message: str


def exit_status(exit_code: int, failed: int) -> Problem | None:
    """Compare the test command's exit code with the failures in its report."""
    if exit_code == TIMEOUT_EXIT:
        return Problem(
            code="timed-out",
            message="the test command hit the time limit, so its report may be partial",
        )
    if exit_code < 0 or exit_code > 128:
        return Problem(
            code="killed",
            message=f"the test command was killed (exit {exit_code}), so its report may be partial",
        )
    if exit_code != 0 and not failed:
        return Problem(
            code="exit-without-failure",
            message=f"the test command exited {exit_code}, but its report lists no failing test",
        )
    if exit_code == 0 and failed:
        return Problem(
            code="failure-without-exit",
            message=f"the report lists {failed} failing test(s), but the test command exited 0",
        )
    return None


def digest(report: Path) -> tuple[str | None, Problem | None]:
    """The SHA-256 of a report, refusing anything but a regular file.

    The sandbox user owns the report directory, so a link or a pipe there could point
    Forge at another file or hang it. A missing report is (None, None).

    The check and the read use one open descriptor: the file is opened without following
    a link and without waiting for a writer, and only then asked what it is. Checking the
    path first and reading it after left a gap in which a regular file could be swapped
    for a pipe (Forge then waits forever) or a link (Forge hashes another file).
    """
    try:
        fd = os.open(report, _OPEN_FLAGS)
    except FileNotFoundError:
        return None, None
    except OSError as error:
        # A link (ELOOP) or a socket (ENXIO) at the report's path is no report.
        if error.errno in (errno.ELOOP, errno.ENXIO):
            return None, _not_a_file(report)
        return None, Problem(code="report-unreadable", message=f"{report.name} can't be read")
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None, _not_a_file(report)
        sha = hashlib.sha256()
        with os.fdopen(fd, "rb", closefd=False) as stream:
            for block in iter(lambda: stream.read(1 << 16), b""):
                sha.update(block)
        return sha.hexdigest(), None
    except OSError:
        return None, Problem(code="report-unreadable", message=f"{report.name} can't be read")
    finally:
        os.close(fd)


def _not_a_file(report: Path) -> Problem:
    return Problem(code="report-not-a-file", message=f"{report.name} is not a regular file")


def unchanged(report: Path, before: str | None) -> Problem | None:
    """Check that a report still has the hash it had before Forge parsed it."""
    after, problem = digest(report)
    if problem is None and after == before:
        return None
    return Problem(code="report-changed", message=f"{report.name} changed while Forge read it")


def review(
    base: list[Problem], head: list[Problem], new_tests_not_run: list[str]
) -> tuple[list[str], list[str]]:
    """Split the head run's problems into (errors to gate on, notes to list).

    A problem the merge base has too was there before the PR, so it's listed, not gated.
    Tests the PR adds that never ran are listed: they are no evidence for the change.
    """
    known = {p.code for p in base}
    errors = [p.message for p in head if p.code not in known]
    notes = [f"{p.message} (also at the merge base)" for p in head if p.code in known]
    if new_tests_not_run:
        names = ", ".join(new_tests_not_run[:5])
        more = len(new_tests_not_run) - 5
        notes.append(
            f"{len(new_tests_not_run)} new test(s) didn't run: {names}"
            + (f" and {more} more" if more > 0 else "")
        )
    return errors, notes
