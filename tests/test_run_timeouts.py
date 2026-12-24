"""``forge mutate`` and ``forge coverage-map`` refuse timeouts below one second.

Below a second every run times out at once. In ``forge mutate`` a timed-out mutant counts
as caught, so ``--mutant-timeout -1`` scored 100% without a test running.
"""

from pathlib import Path

import pytest

from forge import cli
from tests.test_mutation import GRADE, WEAK, _pr


def _mutate(tmp_path: Path, *extra: str) -> list[str]:
    return ["mutate", "--repo", str(tmp_path), "--base", "main",
            "--out", str(tmp_path / "mutation.json"), "--allow-exec", *extra]  # fmt: skip


def _coverage_map(tmp_path: Path, *extra: str) -> list[str]:
    return ["coverage-map", "--repo", str(tmp_path), "--base", "main",
            "--out", str(tmp_path / "map.json"), *extra]  # fmt: skip


@pytest.mark.parametrize(
    "flags",
    [
        ("--mutant-timeout", "-1"),
        ("--mutant-timeout", "0"),
        ("--timeout", "0"),
        ("--timeout", "-5"),
    ],
)
def test_mutate_refuses_a_timeout_below_one_second(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], flags: tuple[str, str]
) -> None:
    assert cli.main(_mutate(tmp_path, *flags)) == 2
    err = capsys.readouterr().err
    assert "--timeout and --mutant-timeout must be at least 1 second" in err
    assert not (tmp_path / "mutation.json").exists()  # no evidence file to show


def test_a_negative_mutant_timeout_cannot_make_weak_tests_look_complete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": WEAK})
    out = tmp_path / "mutation.json"
    args = ["mutate", "--repo", str(repo), "--base", base, "--head", head,
            "--out", str(out), "--allow-exec", "--mutant-timeout", "-1"]  # fmt: skip
    assert cli.main(args) == 2  # before: exit 0, "100% of mutants caught (5 of 5; 5 timed out)"
    assert "must be at least 1 second" in capsys.readouterr().err
    assert not out.exists()


def test_mutate_takes_one_second(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "no-such-map.json"
    args = _mutate(tmp_path, "--timeout", "1", "--mutant-timeout", "1",
                   "--coverage-map", str(missing))  # fmt: skip
    assert cli.main(args) == 2  # past the timeout check: stopped by the missing map
    err = capsys.readouterr().err
    assert "must be at least 1 second" not in err
    assert "no-such-map.json" in err


@pytest.mark.parametrize("value", ["0", "-1"])
def test_coverage_map_refuses_a_timeout_below_one_second(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    assert cli.main(_coverage_map(tmp_path, "--allow-exec", "--timeout", value)) == 2
    assert "--timeout must be at least 1 second" in capsys.readouterr().err
    assert not (tmp_path / "map.json").exists()


def test_coverage_map_takes_one_second(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(_coverage_map(tmp_path, "--timeout", "1")) == 2  # stopped at --allow-exec
    err = capsys.readouterr().err
    assert "must be at least 1 second" not in err
    assert "--allow-exec" in err
