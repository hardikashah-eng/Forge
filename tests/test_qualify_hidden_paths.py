"""Hidden files go only inside the judge folder, whatever links the agent committed.

The judged tree is the agent's commit. A symlink there, at a hidden file's path or at a
folder on the way to it, sent Forge's own copy (as the Forge user, outside the sandbox)
wherever the link pointed, and left the hidden check there for a later agent to read.
"""

import os
import subprocess
from pathlib import Path

import pytest

from forge import qualify
from forge.suite import Case, HiddenFile, Suite
from forge.testrun import Sandbox

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}
HIDDEN = "HIDDEN_CHECK = True\n"


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True, env={**os.environ, **GIT_ENV})  # fmt: skip
    return proc.stdout.strip()


def _commit(tmp_path: Path, files: dict[str, str], links: dict[str, str]) -> tuple[Path, str]:
    """A repo whose one commit holds ``files`` and the symlinks ``links`` (path: pointee)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for name, text in {"app.py": "X = 1\n", **files}.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    for name, pointee in links.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).symlink_to(pointee)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    return repo, _git(repo, "rev-parse", "HEAD")


def _judge(tmp_path: Path, repo: Path, head: str, target: str, check: str = "true") -> Path:
    """Judge ``head`` with one hidden file copied to ``target``; returns the judge folder."""
    suite_dir = tmp_path / "suite"
    suite_dir.mkdir()
    (suite_dir / "hidden.py").write_text(HIDDEN, encoding="utf-8")
    suite = Suite(name="judge", version=1, cases=[], path=suite_dir)
    case = Case(id="c", set="regression", repo=".", base=head, task="", check=check,
                hidden=[HiddenFile(source="hidden.py", target=target)])  # fmt: skip
    home = tmp_path / "home"
    home.mkdir()
    judge = tmp_path / "judge"
    code = qualify._judge_check(case, suite, repo, head, judge, Sandbox(None, timeout=60),
                                home, tmp_path / "check.log")  # fmt: skip
    assert code == 0, (tmp_path / "check.log").read_text(errors="replace")
    return judge


def _outside(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    outside.mkdir()
    return outside


# ── fixed: these failed on main ─────────────────────────────────────────────────────


def test_a_linked_folder_on_the_way_does_not_take_the_hidden_file_out(tmp_path: Path) -> None:
    outside = _outside(tmp_path)
    repo, head = _commit(tmp_path, {}, {"tests/hidden": str(outside)})
    judge = _judge(tmp_path, repo, head, "tests/hidden/test_x.py",
                   check="grep -q HIDDEN_CHECK tests/hidden/test_x.py")  # fmt: skip
    assert list(outside.iterdir()) == []
    placed = judge / "tests" / "hidden" / "test_x.py"
    assert not (judge / "tests" / "hidden").is_symlink()
    assert placed.read_text() == HIDDEN


def test_a_relative_link_out_of_the_tree_is_not_followed(tmp_path: Path) -> None:
    outside = _outside(tmp_path)
    repo, head = _commit(tmp_path, {}, {"tests": "../outside"})  # judge/tests -> tmp/outside
    judge = _judge(tmp_path, repo, head, "tests/test_x.py")
    assert list(outside.iterdir()) == []
    assert (judge / "tests" / "test_x.py").read_text() == HIDDEN


def test_a_link_at_the_hidden_file_itself_is_replaced_not_written_through(
    tmp_path: Path,
) -> None:
    outside = _outside(tmp_path)
    victim = outside / "victim.txt"
    victim.write_text("keep me\n", encoding="utf-8")
    repo, head = _commit(tmp_path, {}, {"tests/test_x.py": str(victim)})
    judge = _judge(tmp_path, repo, head, "tests/test_x.py")
    assert victim.read_text() == "keep me\n"
    placed = judge / "tests" / "test_x.py"
    assert not placed.is_symlink()
    assert placed.read_text() == HIDDEN


def test_a_target_that_climbs_out_of_the_tree_is_refused(tmp_path: Path) -> None:
    repo, head = _commit(tmp_path, {}, {})
    with pytest.raises(RuntimeError, match="not a path inside the tree"):
        _judge(tmp_path, repo, head, "../escaped.py")
    assert not (tmp_path / "escaped.py").exists()


def test_a_file_where_a_folder_goes_becomes_the_folder(tmp_path: Path) -> None:
    # On main mkdir raised FileExistsError and the whole qualification run stopped.
    repo, head = _commit(tmp_path, {"tests": "not a folder\n"}, {})
    judge = _judge(tmp_path, repo, head, "tests/test_x.py")
    assert (judge / "tests" / "test_x.py").read_text() == HIDDEN


def test_a_folder_at_the_hidden_files_path_does_not_swallow_it(tmp_path: Path) -> None:
    # On main the copy landed inside the folder (tests/test_x.py/hidden.py), so the check
    # never saw the hidden file at its path.
    repo, head = _commit(tmp_path, {"tests/test_x.py/decoy.py": "Y = 2\n"}, {})
    judge = _judge(tmp_path, repo, head, "tests/test_x.py",
                   check="grep -q HIDDEN_CHECK tests/test_x.py")  # fmt: skip
    assert (judge / "tests" / "test_x.py").read_text() == HIDDEN


# ── kept: these passed on main and still do ─────────────────────────────────────────


def test_a_linked_folder_inside_the_tree_is_followed(tmp_path: Path) -> None:
    repo, head = _commit(tmp_path, {"shared/conftest.py": "Z = 3\n"}, {"tests": "shared"})
    judge = _judge(tmp_path, repo, head, "tests/test_x.py",
                   check="grep -q HIDDEN_CHECK tests/test_x.py")  # fmt: skip
    assert (judge / "tests").is_symlink()
    assert (judge / "shared" / "test_x.py").read_text() == HIDDEN
    assert (judge / "shared" / "conftest.py").read_text() == "Z = 3\n"


def test_a_plain_hidden_file_replaces_the_agents_copy(tmp_path: Path) -> None:
    repo, head = _commit(tmp_path, {"tests/test_x.py": "agent's version\n"}, {})
    judge = _judge(tmp_path, repo, head, "./tests/test_x.py")
    assert (judge / "tests" / "test_x.py").read_text() == HIDDEN
    assert (judge / "app.py").read_text() == "X = 1\n"
