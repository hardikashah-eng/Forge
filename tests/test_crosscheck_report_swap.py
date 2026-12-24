"""The test report can't be swapped for a pipe or a link while Forge hashes it.

The sandbox user owns the report directory, and code under test may still be running
when Forge reads the report. ``crosscheck.digest`` used to check the path and then read
it by name: a swap in between hung Forge on a pipe, or hashed a file it was pointed at.
"""

from __future__ import annotations

import hashlib
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from forge import crosscheck

REPORT = '<testsuite><testcase name="test_a"/></testsuite>'


def _with_timeout(call: Callable[[], Any], fifo: Path, seconds: float = 5.0) -> Any:
    """Run ``call`` in a thread; if it's still blocked on ``fifo`` after ``seconds``,
    let it go (open the pipe for writing and close it) and fail the test."""
    result: list[Any] = []
    worker = threading.Thread(target=lambda: result.append(call()), daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        writer = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)  # the blocked read sees EOF
        os.close(writer)
        worker.join(seconds)
        pytest.fail("digest blocked on a pipe swapped in for the report")
    return result[0]


def _swap_for_fifo(report: Path) -> None:
    report.unlink()
    os.mkfifo(report)


def _swap_for_link(report: Path, target: Path) -> None:
    report.unlink()
    report.symlink_to(target)


@pytest.fixture
def report(tmp_path: Path) -> Path:
    path = tmp_path / "junit.xml"
    path.write_text(REPORT)
    return path


def test_a_pipe_swapped_in_after_the_path_was_checked_does_not_hang(
    report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The swap lands right after a check of the path says "regular file".
    real_lstat = Path.lstat

    def lstat_then_swap(self: Path) -> os.stat_result:
        result = real_lstat(self)
        if self == report and not report.is_fifo():
            _swap_for_fifo(report)
        return result

    monkeypatch.setattr(Path, "lstat", lstat_then_swap)
    sha, problem = _with_timeout(lambda: crosscheck.digest(report), report)
    # Either the file Forge opened was still the report, or Forge refused the pipe.
    assert (sha is None) == (problem is not None)
    if problem is not None:
        assert problem.code == "report-not-a-file"


def test_a_pipe_swapped_in_before_the_open_is_refused(
    report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_open = os.open

    def swap_then_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == report and not report.is_fifo():
            _swap_for_fifo(report)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    sha, problem = _with_timeout(lambda: crosscheck.digest(report), report)
    assert sha is None
    assert problem is not None and problem.code == "report-not-a-file"


def test_a_link_swapped_in_before_the_open_is_not_followed(
    report: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path / "elsewhere.xml"
    elsewhere.write_text(REPORT)
    real_open = os.open

    def swap_then_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == report and not report.is_symlink():
            _swap_for_link(report, elsewhere)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    sha, problem = crosscheck.digest(report)
    assert sha is None
    assert problem is not None and problem.code == "report-not-a-file"


def test_a_report_that_is_already_a_pipe_or_a_directory_is_refused(tmp_path: Path) -> None:
    fifo = tmp_path / "junit.xml"
    os.mkfifo(fifo)
    sha, problem = _with_timeout(lambda: crosscheck.digest(fifo), fifo)
    assert sha is None and problem is not None and problem.code == "report-not-a-file"

    directory = tmp_path / "report.json"
    directory.mkdir()
    sha, problem = crosscheck.digest(directory)
    assert sha is None and problem is not None and problem.code == "report-not-a-file"


def test_a_regular_report_hashes_as_before(report: Path) -> None:
    assert crosscheck.digest(report) == (hashlib.sha256(REPORT.encode()).hexdigest(), None)
    assert crosscheck.unchanged(report, hashlib.sha256(REPORT.encode()).hexdigest()) is None
    report.write_text(REPORT + " ")
    changed = crosscheck.unchanged(report, hashlib.sha256(REPORT.encode()).hexdigest())
    assert changed is not None and changed.code == "report-changed"
