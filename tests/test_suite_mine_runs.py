"""forge suite-mine: a case is kept only on tests that ran (``--runs``/``--limit`` >= 1)."""

from pathlib import Path

import pytest

from forge import cli, suite_mine
from tests.test_suite_mine import _history

BAD = ["0", "-1"]


def _never_passes(calls: list[Path]) -> suite_mine.Runner:
    def run(command: str, tree: Path) -> int:
        calls.append(tree)
        return 1

    return run


@pytest.mark.parametrize("runs", [0, -1])
def test_mine_refuses_fewer_than_one_run_before_reading_history(tmp_path: Path, runs: int) -> None:
    repo, _ = _history(tmp_path / "r")
    calls: list[Path] = []

    with pytest.raises(ValueError, match=f"runs must be at least 1, got {runs}"):
        suite_mine.mine(repo, runner=_never_passes(calls), runs=runs)

    assert calls == []


def test_check_refuses_fewer_than_one_run(tmp_path: Path) -> None:
    repo, _ = _history(tmp_path / "r")
    candidate = next(c for c in suite_mine.candidates(repo, "HEAD", suite_mine.DEFAULT_TESTS)
                     if c.tests and c.code)  # fmt: skip
    calls: list[Path] = []

    with pytest.raises(ValueError, match="runs must be at least 1, got 0"):
        suite_mine.check(repo, candidate, "true", _never_passes(calls), runs=0)

    assert calls == []


def test_one_run_still_judges_every_candidate(tmp_path: Path) -> None:
    repo, _ = _history(tmp_path / "r")
    calls: list[Path] = []

    result = suite_mine.mine(repo, runner=_never_passes(calls), runs=1)

    assert result.cases == []
    reasons = {r.pr: r.reason for r in result.rejected}
    assert reasons["#2"] == reasons["#4"] == "its tests fail on the merged tree"
    assert len(calls) == 4  # before and after, once each, for #2 and #4


def _refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err


@pytest.mark.parametrize("option", ["--runs", "--limit"])
@pytest.mark.parametrize("value", BAD)
def test_command_refuses_counts_below_one_and_writes_no_suite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], option: str, value: str
) -> None:
    repo, _ = _history(tmp_path / "r")
    out = tmp_path / "out"
    argv = ["suite-mine", str(repo), "--name", "calc", "--out", str(out),
            "--test-command", "false {tests}", f"{option}={value}"]  # fmt: skip

    err = _refused(argv, capsys)

    assert f"argument {option}: must be at least 1, got {int(value)}" in err
    assert not out.exists()


def test_command_names_a_count_that_isnt_a_whole_number(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, _ = _history(tmp_path / "r")
    argv = ["suite-mine", str(repo), "--name", "calc", "--out", str(tmp_path / "out"),
            "--runs", "twice"]  # fmt: skip

    assert "argument --runs: not a whole number: 'twice'" in _refused(argv, capsys)


def test_command_with_one_run_keeps_no_case_whose_tests_never_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, _ = _history(tmp_path / "r")
    out = tmp_path / "out"
    argv = ["suite-mine", str(repo), "--name", "calc", "--out", str(out),
            "--test-command", "false {tests}", "--runs", "1", "--limit", "1"]  # fmt: skip

    assert cli.main(argv) == 0

    err = capsys.readouterr().err
    assert "0 cases from 3 PRs scanned" in err
    assert "its tests fail on the merged tree" in err
