"""When git finds no merge base, Forge says why and what to do instead of an empty reason.

``git merge-base`` exits 1 and prints nothing when two commits share no history. That
happens in a shallow clone whose history stops before the fork point (the default
``actions/checkout`` fetches one commit) and with unrelated branches. Forge used to print
``forge: git merge-base <sha> <sha>: `` and exit 2, with no hint to fetch more history or
pass ``--no-merge-base``.
"""

import subprocess
from pathlib import Path

import pytest

from forge import cli, gitutil


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, name: str, text: str, message: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def _origin(tmp_path: Path) -> Path:
    """main with two commits, a feature branch off the second, then one more on main."""
    repo = tmp_path / "origin"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "forge@example.com")
    _git(repo, "config", "user.name", "Forge Test")
    _commit(repo, "app.py", "x = 1\n", "init")
    _commit(repo, "app.py", "x = 2\n", "second")
    _git(repo, "checkout", "-q", "-b", "feat")
    _commit(repo, "feature.py", "y = 1\n", "feature")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "app.py", "x = 3\n", "third")
    return repo


def _shallow(tmp_path: Path) -> Path:
    """A one-commit-deep clone of both branches: neither reaches the fork point."""
    origin = _origin(tmp_path)
    clone = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth=1", "--no-single-branch", origin.as_uri(), str(clone)],
        check=True,
        capture_output=True,
    )
    return clone


def test_shallow_clone_says_to_fetch_more_history(tmp_path: Path) -> None:
    clone = _shallow(tmp_path)
    base = gitutil.resolve(clone, "origin/main")
    head = gitutil.resolve(clone, "origin/feat")
    with pytest.raises(gitutil.GitError) as err:
        gitutil.merge_base(clone, base, head)
    message = str(err.value)
    assert message.startswith(f"git merge-base {base} {head}: ")
    assert "shallow" in message
    assert "fetch-depth: 0" in message
    assert "--no-merge-base" in message


def test_unrelated_histories_say_so(tmp_path: Path) -> None:
    repo = _origin(tmp_path)
    _git(repo, "checkout", "-q", "--orphan", "other")
    _commit(repo, "other.py", "z = 1\n", "unrelated root")
    with pytest.raises(gitutil.GitError) as err:
        gitutil.merge_base(repo, gitutil.resolve(repo, "main"), gitutil.resolve(repo, "other"))
    message = str(err.value)
    assert "share no history" in message
    assert "--no-merge-base" in message
    assert "shallow" not in message


def test_other_git_errors_keep_gits_own_reason(tmp_path: Path) -> None:
    repo = _origin(tmp_path)
    with pytest.raises(gitutil.GitError) as err:
        gitutil.merge_base(repo, "main", "no-such-branch")
    message = str(err.value)
    assert message.startswith("git merge-base main no-such-branch: ")
    assert "no-such-branch" in message.split(": ", 1)[1]
    assert "--no-merge-base" not in message


def test_found_merge_base_is_unchanged(tmp_path: Path) -> None:
    repo = _origin(tmp_path)
    fork = _git(repo, "rev-parse", "main~1")
    assert gitutil.merge_base(repo, "main", "feat") == fork


def test_forge_score_prints_the_hint(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clone = _shallow(tmp_path)
    args = ["score", "--repo", str(clone), "--base", "origin/main", "--head", "origin/feat"]
    assert cli.main(args) == 2
    err = capsys.readouterr().err
    assert "forge: git merge-base " in err
    assert "fetch-depth: 0" in err
    assert "--no-merge-base" in err
