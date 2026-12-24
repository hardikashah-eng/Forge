"""scan-repo, propose-profile and detect-drift refuse counts below 1 instead of misreporting.

Before: ``--window-days -30`` read no history and proposed every area below the default
criticality, ``--depth -1`` lumped unrelated files under ``*`` and ``--top -1`` dropped the
last row of the ranking, each exiting 0.
"""

import json
from pathlib import Path

import pytest

from forge import cli
from tests.test_profiling import repo  # noqa: F401 - a fixture

__all__ = ["repo"]

BAD = ["0", "-1", "-30"]


def _refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err


@pytest.mark.parametrize("command", ["scan-repo", "propose-profile", "detect-drift"])
@pytest.mark.parametrize("option", ["--window-days", "--depth"])
@pytest.mark.parametrize("value", BAD)
def test_history_counts_below_one_are_refused(
    repo: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
    command: str,
    option: str,
    value: str,
) -> None:
    err = _refused([command, "--repo", str(repo), f"{option}={value}"], capsys)
    assert f"argument {option}: must be at least 1, got {int(value)}" in err
    assert not (repo / ".forge" / "risk-profile.proposed.yaml").exists()


@pytest.mark.parametrize("value", BAD)
def test_scan_repo_top_below_one_is_refused(
    repo: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    err = _refused(["scan-repo", "--repo", str(repo), f"--top={value}"], capsys)
    assert f"argument --top: must be at least 1, got {int(value)}" in err


def test_a_count_that_isnt_a_whole_number_is_named(
    repo: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    err = _refused(["scan-repo", "--repo", str(repo), "--window-days", "a year"], capsys)
    assert "argument --window-days: not a whole number: 'a year'" in err


def test_counts_of_one_and_more_still_scan(
    repo: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["scan-repo", "--repo", str(repo), "--top", "1", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1
    argv = ["propose-profile", "--repo", str(repo), "--out", "-"]
    assert cli.main([*argv, "--window-days", "1", "--depth", "1"]) == 0
    assert "\nwindow_days: 1\n" in capsys.readouterr().out
    assert cli.main(argv) == 0
    assert "\nwindow_days: 365\n" in capsys.readouterr().out
