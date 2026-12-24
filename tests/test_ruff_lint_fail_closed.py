"""A ruff lint run that exits abnormally is a check that couldn't run, never a clean lint.

``ruff check --exit-zero`` exits 0 whatever it finds. An unknown selector in the standards
exits 2 and a missing ruff module exits 1, both with nothing on stdout, which used to parse
as an empty finding list: lint was recorded as run and clean, and Compliance passed.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from forge import compliance
from forge.runners import RunResult
from forge.runners import python as py_runner
from forge.runners.python import PythonRunner
from forge.standards import CheckSpec
from tests.test_compliance import _commit, _repo

UNKNOWN_SELECTOR = "ruff failed\n  Cause: Unknown rule selector `XYZ999` in `select` from the CLI\n"


Tool = Callable[..., subprocess.CompletedProcess[str]]


def _done(
    args: tuple[str, ...], returncode: int, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(list(args), returncode, stdout, stderr)


def _fake_tool(lint: tuple[int, str, str]) -> Tool:
    """Stand-in for ``_tool``: ruff check answers ``lint``; every other tool is clean."""

    def fake(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        if "--version" in args:
            return _done(args, 0, f"{args[0]} 0.0.0\n")
        if args[:2] == ("ruff", "check"):
            return _done(args, *lint)
        if args[:2] == ("ruff", "format"):
            return _done(args, 0, "[]")
        return _done(args, 0)  # mypy: no errors

    return fake


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr"),
    [
        (2, "", UNKNOWN_SELECTOR),  # a selector the pinned ruff doesn't know
        (1, "", "/usr/bin/python: No module named ruff\n"),  # no ruff in this interpreter
        (2, "[]", ""),  # abnormal exit, even with parseable output
        (2, "", ""),  # abnormal exit with nothing said
    ],
)
def test_abnormal_ruff_exit_is_a_check_that_could_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str, stderr: str
) -> None:
    monkeypatch.setattr(py_runner, "_tool", _fake_tool((returncode, stdout, stderr)))
    result = RunResult()

    PythonRunner()._lint(tmp_path, ["a.py"], CheckSpec(select=["XYZ999"]), result)  # noqa: SLF001

    assert "lint" not in result.checks_run
    assert result.checks_failed_to_run["lint"]
    assert result.findings == []


def test_failure_reason_names_the_exit_code_when_ruff_says_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(py_runner, "_tool", _fake_tool((2, "", "")))
    result = RunResult()

    PythonRunner()._lint(tmp_path, ["a.py"], CheckSpec(), result)  # noqa: SLF001

    assert result.checks_failed_to_run["lint"] == "ruff exited 2"


def test_clean_ruff_run_still_counts_as_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(py_runner, "_tool", _fake_tool((0, "[]", "")))
    result = RunResult()

    PythonRunner()._lint(tmp_path, ["a.py"], CheckSpec(), result)  # noqa: SLF001

    assert result.checks_run == ["lint"]
    assert result.checks_failed_to_run == {}


def test_lint_that_could_not_run_fails_the_gate_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(py_runner, "_tool", _fake_tool((2, "", UNKNOWN_SELECTOR)))
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/mod.py": "VALUE: int = 1\n"}, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert "lint" not in python.checks_run
    assert python.status == "incomplete"
    assert verdict.gate == "block"  # the default on_check_error
    assert any("check could not run (lint" in item for item in verdict.incomplete_evidence)
