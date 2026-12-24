"""Readability's naming signal: a ruff run that gave no verdict is unmeasured, never clean."""

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from forge import scorecard
from forge.dimensions import DimensionResult, Signal
from forge.dimensions import readability as readability_mod
from tests.test_compliance import _commit, _repo

# One touched function, 50 lines long: length and nesting are measured either way.
BADLY_NAMED = (
    "def Total(Prices: list[int]) -> int:\n"
    + "".join(f"    Prices = Prices + [{i}]\n" for i in range(48))
    + "    return sum(Prices)\n"
)


def _ruff(
    returncode: int, stdout: str = "", stderr: str = ""
) -> Callable[..., subprocess.CompletedProcess[str]]:
    def fake(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(args), returncode, stdout, stderr)

    return fake


def _score(tmp_path: Path) -> DimensionResult:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/calc.py": BADLY_NAMED}, "head")
    d = scorecard.score(repo, base, head, only=["readability"]).dimension("readability")
    assert d is not None
    return d


def _naming(d: DimensionResult) -> Signal:
    return next(s for s in d.signals if s.id == "naming")


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr"),
    [
        (1, "", "/usr/bin/python: No module named ruff\n"),  # ruff isn't installed
        (2, "[", "error: Ruff crashed\n"),  # a crash with partial output
        (0, '{"not": "a list"}', ""),  # output that isn't a list of findings
    ],
)
def test_naming_is_unmeasured_when_ruff_gives_no_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str, stderr: str
) -> None:
    monkeypatch.setattr(readability_mod, "_tool", _ruff(returncode, stdout, stderr))

    d = _score(tmp_path)

    naming = _naming(d)
    assert naming.raw is None  # was 0.0: no findings read as perfectly named
    assert naming.points == 0
    assert any(i.startswith("naming check could not run") for i in d.incomplete)
    assert not [i for i in d.items if i.signal == "naming"]
    # The other signals still score: length 50 (good 40, bad 120) and nesting 0.
    assert d.score is not None and d.score < 100


def test_the_reason_ruff_gave_is_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        readability_mod, "_tool", _ruff(1, "", "/usr/bin/python: No module named ruff\n")
    )

    d = _score(tmp_path)

    assert "naming check could not run (ruff exited 1: /usr/bin/python: No module named ruff)" in (
        d.incomplete
    )


def test_a_clean_ruff_run_still_reads_as_no_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(readability_mod, "_tool", _ruff(0, "[]"))

    d = _score(tmp_path)

    assert _naming(d).raw == 0.0
    assert not any("naming check" in i for i in d.incomplete)


def test_findings_from_a_ruff_run_that_worked_still_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        finding = {
            "filename": str(cwd / "src/pkg/calc.py"),
            "location": {"row": 1, "column": 5},
            "code": "N802",
            "message": "Function name `Total` should be lowercase",
        }
        return subprocess.CompletedProcess(list(args), 0, json.dumps([finding]), "")

    monkeypatch.setattr(readability_mod, "_tool", fake)

    d = _score(tmp_path)

    assert _naming(d).raw == pytest.approx(100 / 50)  # 1 finding in 50 changed lines
    assert [i.message for i in d.items if i.signal == "naming"] == [
        "N802: Function name `Total` should be lowercase"
    ]


def test_syntax_errors_ruff_reports_are_not_naming_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ruff 0.16 reports syntax errors even with --select N, under the code "invalid-syntax".
    def fake(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        finding = {
            "filename": str(cwd / "src/pkg/broken.py"),
            "location": {"row": 1, "column": 13},
            "code": "invalid-syntax",
            "message": "Expected a parameter or the end of the parameter list",
        }
        return subprocess.CompletedProcess(list(args), 0, json.dumps([finding]), "")

    monkeypatch.setattr(readability_mod, "_tool", fake)
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/broken.py": "def total(:\n    pass\n"}, "head")

    d = scorecard.score(repo, base, head, only=["readability"]).dimension("readability")

    assert d is not None
    assert "src/pkg/broken.py: could not be parsed" in d.incomplete
    assert _naming(d).raw == 0.0  # was 50.0: one "naming finding" in 2 changed lines
    assert not [i for i in d.items if i.signal == "naming"]
