"""forge suite-mine: cases mined from merged PRs whose own tests prove them."""

import itertools
import json
import subprocess
import sys
from pathlib import Path

import pytest

from forge import cli, gitutil, qualify, suite, suite_mine
from forge.testrun import Sandbox
from tests.test_compliance import _commit, _repo

COMMAND = f"{sys.executable} -m pytest -q -p no:cacheprovider {{tests}}"
ADD = "def add(a: int, b: int) -> int:\n    return a + b\n"
MUL = ADD + "\n\ndef mul(a: int, b: int) -> int:\n    return a * b\n"
TEST_ADD = "from calc import add\n\n\ndef test_add() -> None:\n    assert add(2, 2) == 4\n"
TEST_MUL = (
    TEST_ADD
    + "\n\ndef test_mul() -> None:\n    from calc import mul\n\n    assert mul(2, 3) == 6\n"
)  # noqa: E501


def _history(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    tmp_path.mkdir(parents=True)
    repo = _repo(tmp_path)
    shas = {
        "base": _commit(
            repo, {"calc.py": ADD, "tests/test_calc.py": TEST_ADD, "tests/__init__.py": ""}, "Start"
        ),  # fmt: skip
        "mul": _commit(
            repo,
            {"calc.py": MUL, "tests/test_calc.py": TEST_MUL},
            "Add mul (#2)\n\nmul(a, b) multiplies two ints.",
        ),  # fmt: skip
        "docs": _commit(repo, {"README.md": "calc\n"}, "Docs (#3)"),
        "refactor": _commit(
            repo, {"calc.py": MUL + "\n", "tests/test_calc.py": TEST_MUL + "\n"}, "Tidy (#4)"
        ),  # fmt: skip
    }
    return repo, shas


def _runner(tmp_path: Path) -> suite_mine.Runner:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return suite_mine.sandbox_runner(Sandbox(None, 120), home)


def test_keeps_only_prs_whose_tests_fail_before_and_pass_after(tmp_path: Path) -> None:
    repo, shas = _history(tmp_path / "r")

    result = suite_mine.mine(repo, command=COMMAND, runner=_runner(tmp_path))

    assert [c.pr for c in result.cases] == ["#2"]
    case = result.cases[0]
    assert (case.parent, case.code, case.tests) == (shas["base"], ["calc.py"],
                                                     ["tests/test_calc.py"])  # fmt: skip
    reasons = {r.pr: r.reason for r in result.rejected}
    assert reasons["#4"] == "its tests already pass without the change"
    assert reasons["#3"] == "doesn't change both code and tests"


def test_flaky_tests_are_dropped(tmp_path: Path) -> None:
    repo, _ = _history(tmp_path / "r")
    flips = itertools.cycle([0, 1])

    result = suite_mine.mine(repo, runner=lambda command, tree: next(flips))

    assert not result.cases
    assert any(r.reason.startswith("flaky") for r in result.rejected)


def test_review_filter_keeps_only_reviewed_prs(tmp_path: Path) -> None:
    repo, _ = _history(tmp_path / "r")
    reviewed = tmp_path / "reviewed.jsonl"
    reviewed.write_text(json.dumps({"pr": 4}) + "\n" + json.dumps({"pr": "#9"}) + "\n")

    result = suite_mine.mine(repo, command=COMMAND, runner=_runner(tmp_path),
                             reviewed=suite_mine.load_reviewed(reviewed))  # fmt: skip

    assert not result.cases
    assert {r.pr: r.reason for r in result.rejected}["#2"] == "no human review comment"


def test_written_suite_loads_and_its_check_judges_the_original_fix(tmp_path: Path) -> None:
    repo, shas = _history(tmp_path / "r")
    result = suite_mine.mine(repo, command=COMMAND, runner=_runner(tmp_path))

    directory = suite_mine.write(repo, "HEAD", result, tmp_path / "suites", "calc", 1, COMMAND,
                                 "https://github.com/o/calc")  # fmt: skip

    loaded = suite.load(directory)
    case = loaded.cases[0]
    assert (case.id, case.set, case.base) == ("calc-2", "improvement", shas["base"])
    assert case.footprint == ["calc.py"] and "multiplies" in case.task
    assert case.provenance.source == "https://github.com/o/calc/pull/2"
    assert not gitutil.run_git(repo, "for-each-ref", "refs/heads/forge-suite-mine")
    with pytest.raises(FileExistsError):
        suite_mine.write(repo, "HEAD", result, tmp_path / "suites", "calc", 1, COMMAND)


def test_the_agent_cannot_recover_the_fix_from_git(tmp_path: Path) -> None:
    repo, shas = _history(tmp_path / "r")
    result = suite_mine.mine(repo, command=COMMAND, runner=_runner(tmp_path))
    loaded = suite.load(suite_mine.write(repo, "HEAD", result, tmp_path / "s", "calc", 1, COMMAND))
    work = tmp_path / "work"

    qualify.checkout(loaded, loaded.cases[0], work)

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "-C", str(work), *args], capture_output=True, text=True,
                              check=False)  # fmt: skip

    later = [shas["mul"], shas["docs"], shas["refactor"]]
    assert all(git("cat-file", "-e", sha).returncode != 0 for sha in later)
    reachable = git("log", "--all", "--reflog", "--format=%H").stdout.split()
    assert reachable == [shas["base"]]
    assert not git("remote").stdout.strip()
    assert "mul" not in (work / "calc.py").read_text()


def test_command_writes_a_suite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = _history(tmp_path / "r")
    args = ["suite-mine", str(repo), "--name", "calc", "--out", str(tmp_path / "out"),
            "--test-command", COMMAND]  # fmt: skip

    assert cli.main(args) == 0
    assert (tmp_path / "out" / "calc.v1" / "suite.yaml").is_file()
    assert "1 cases from" in capsys.readouterr().err
    assert cli.main(args) == 2
