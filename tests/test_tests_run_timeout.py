"""``forge tests run`` refuses a ``--timeout`` below one second.

Below a second every setup and test command times out at once. On ``main`` the command
still exited 0 and wrote evidence saying "setup failed (124)" for both trees, blaming the
repository's setup for Forge's own option.
"""

import argparse
from pathlib import Path

import pytest

from forge import cli
from forge.commands import tests_timeout
from tests.test_compliance import _commit, _repo

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
LIB_TEST = "from lib import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n"


def _pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": LIB_TEST}, "base")
    head = _commit(repo, {"lib.py": LIB + "\n\ndef sub(a: int, b: int) -> int:\n"
                          "    return a - b\n"}, "head")  # fmt: skip
    return repo, base, head


def _tests_run(repo: Path, base: str, head: str, out: Path, timeout: str) -> list[str]:
    # open network: nothing to isolate, so no namespace probe; the timeout decides alone
    return ["tests", "run", "--repo", str(repo), "--base", base, "--head", head,
            "--out", str(out), "--allow-exec", "--network", "open",
            "--setup-network", "open", f"--timeout={timeout}"]  # fmt: skip


@pytest.mark.parametrize("timeout", ["0", "-1", "-1800"])
def test_tests_run_refuses_a_timeout_below_one_second(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], timeout: str
) -> None:
    repo, base, head = _pr(tmp_path)
    out = tmp_path / "evidence.json"
    # before: exit 0, "python base: did not run: setup failed (124)" and the same for head
    assert cli.main(_tests_run(repo, base, head, out, timeout)) == 2
    err = capsys.readouterr().err
    assert "forge: --timeout must be at least 1 second" in err
    assert "setup failed" not in err
    assert not out.exists()  # no evidence file to hand to forge score


def test_the_timeout_is_checked_before_anything_else(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # without --allow-exec or a repository: still the timeout, and nothing is read or run
    out = tmp_path / "evidence.json"
    args = ["tests", "run", "--repo", str(tmp_path / "missing"), "--base", "main",
            "--out", str(out), "--timeout", "0"]  # fmt: skip
    assert cli.main(args) == 2
    assert "--timeout must be at least 1 second" in capsys.readouterr().err
    assert not out.exists()


def _args(*argv: str) -> argparse.Namespace:
    return cli._parser().parse_args(list(argv))


def test_a_timeout_of_one_second_or_more_is_left_to_tests_run() -> None:
    for timeout in ("1", "1800"):
        args = _args("tests", "run", "--base", "main", "--out", "x.json", "--timeout", timeout)
        assert tests_timeout.run(args) is None
    assert tests_timeout.run(_args("tests", "run", "--base", "main", "--out", "x.json")) is None


def test_other_commands_are_not_touched() -> None:
    # forge mutate has its own --timeout; this module answers only for forge tests run
    args = _args("mutate", "--base", "main", "--out", "m.json", "--timeout", "0")
    assert tests_timeout.run(args) is None
    assert tests_timeout.run(_args("score", "--base", "main")) is None


def test_a_valid_timeout_still_reaches_tests_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # the command's own checks still apply: without --allow-exec it refuses as before
    args = ["tests", "run", "--repo", str(tmp_path), "--base", "main",
            "--out", str(tmp_path / "e.json"), "--timeout", "1"]  # fmt: skip
    assert cli.main(args) == 2
    assert "pass --allow-exec" in capsys.readouterr().err
