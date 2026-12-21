"""History, calibration and qualification read paths as they are on disk.

Without ``-z`` git C-quotes a path with a non-ASCII byte, a double quote or a backslash
(``src/pkg/calç.py`` comes back as ``"src/pkg/cal\\303\\247.py"``), so such a file matched
no language and dropped out of history statistics, backtests and qualification results.
"""

import subprocess
from pathlib import Path

import pytest

from forge import backtest, baseline, gitpaths, outcomes, profiling, qualify
from forge.outcomes import Outcome

ODD = ["src/pkg/calç.py", 'src/pkg/q"t.py', "src/pkg/b\\s.py"]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def _commit(repo: Path, message: str, files: dict[str, str]) -> str:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@e.com"],
                 ["config", "user.name", "t"], ["config", "core.quotePath", "true"]):  # fmt: skip
        _git(repo, *args)
    _commit(repo, "init", {"README.md": "hi\n"})
    return repo


def test_split_paths_keeps_raw_names_and_drops_the_trailing_nul() -> None:
    assert gitpaths.split_paths("a.py\0src/calç.py\0") == ["a.py", "src/calç.py"]
    assert gitpaths.split_paths("") == []


def test_log_records_reads_headers_and_paths_of_each_commit(repo: Path) -> None:
    _commit(repo, "fix: odd names", dict.fromkeys(ODD, "x = 1\n"))
    _git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
    raw = _git(repo, "log", "-z", "--format=\x1e%s", "--name-only")
    assert gitpaths.log_records(raw) == [
        ("empty", []),
        ("fix: odd names", sorted(ODD)),
        ("init", ["README.md"]),
    ]


@pytest.mark.parametrize("name", ODD)
def test_backtest_sees_code_in_a_quoted_path(repo: Path, name: str) -> None:
    parent = _git(repo, "rev-parse", "HEAD").strip()
    sha = _commit(repo, "change", {name: "x = 1\n"})
    outcome = Outcome(sha=sha, pr="", title="change", merged_at=0, censored=False)
    assert backtest._changes_code(repo, outcome) == parent


@pytest.mark.parametrize("name", ODD)
def test_baseline_sees_code_in_a_quoted_path(repo: Path, name: str) -> None:
    parent = _git(repo, "rev-parse", "HEAD").strip()
    sha = _commit(repo, "change", {name: "x = 1\n"})
    assert baseline._changes_code(repo, parent, sha)


def test_outcomes_lists_changed_files_as_they_are_on_disk(repo: Path) -> None:
    parent = _git(repo, "rev-parse", "HEAD").strip()
    sha = _commit(repo, "change", dict.fromkeys(ODD, "x = 1\n"))
    pr = outcomes._Pr(sha=sha, parent=parent, time=0, title="change", number="")
    assert sorted(outcomes._changed(repo, pr)) == sorted(ODD)


def test_qualify_records_changed_files_as_they_are_on_disk(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD").strip()
    head = _commit(repo, "change", dict.fromkeys(ODD, "x = 1\n"))
    assert qualify._changed(repo, base, head) == sorted(ODD)


def test_profiling_counts_history_of_a_quoted_path(repo: Path) -> None:
    for i in range(3):
        _commit(repo, f"fix bug {i}", {ODD[0]: f"x = {i}\n"})
    by = {f.path: f for f in profiling.scan(repo).files}
    assert ODD[0] in by
    assert (by[ODD[0]].commits, by[ODD[0]].bugfix) == (3, 3)
