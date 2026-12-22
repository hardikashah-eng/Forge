"""L1 reverted by title: a ``Revert "<title>"`` PR labels the PR it reverted.

Titles repeat ("Bump dependencies", "Update the lockfile"), so the ledger must pick the
latest PR with that title merged before the revert, or the one a ``(#N)`` in the quotes
names, never simply the first PR in history that had the title.
"""

import os
import subprocess
from pathlib import Path

import pytest

from forge import outcomes

DAY = 86_400
START = 1_700_000_000


def _git(repo: Path, *args: str, day: int = 0) -> str:
    stamp = f"@{START + day * DAY} +0000"
    env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env).stdout.strip()  # fmt: skip


def _commit(repo: Path, day: int, message: str, text: str) -> str:
    (repo / "lock.txt").write_text(text, encoding="utf-8")
    _git(repo, "add", "-A", day=day)
    _git(repo, "commit", "-q", "--allow-empty", "-m", message, day=day)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.com")
    _git(path, "config", "user.name", "t")
    return path


def _bumps(repo: Path) -> tuple[str, str]:
    _commit(repo, 0, "Initial (#1)", "0\n")
    first = _commit(repo, 10, "Bump the lockfile (#2)", "1\n")
    second = _commit(repo, 20, "Bump the lockfile (#3)", "2\n")
    return first, second


def _l1(repo: Path) -> dict[str, list[str]]:
    """Each PR's L1 labels, as the short sha of the PR that reverted it."""
    return {o.sha: [lab.by for lab in o.labels if lab.level == "L1"] for o in outcomes.label(repo)}


def test_revert_by_title_labels_the_latest_pr_with_that_title(repo: Path) -> None:
    first, second = _bumps(repo)
    revert = _commit(repo, 25, 'Revert "Bump the lockfile" (#4)', "1\n")

    labels = _l1(repo)

    assert labels[second] == [revert[:12]]
    assert labels[first] == []


def test_revert_naming_a_pr_number_labels_that_pr(repo: Path) -> None:
    first, second = _bumps(repo)
    revert_old = _commit(repo, 25, 'Revert "Bump the lockfile (#2)" (#4)', "x\n")
    revert_new = _commit(repo, 26, 'Revert "Bump the lockfile (#3)" (#5)', "y\n")

    labels = _l1(repo)

    assert labels[first] == [revert_old[:12]]
    assert labels[second] == [revert_new[:12]]


def test_revert_commit_and_title_agree_on_one_pr(repo: Path) -> None:
    # GitHub's revert button: the title quotes the PR and the message names its commit.
    first, second = _bumps(repo)
    message = f'Revert "Bump the lockfile" (#4)\n\nThis reverts commit {second}.'
    revert = _commit(repo, 25, message, "1\n")

    labels = _l1(repo)

    assert labels[second] == [revert[:12]]
    assert labels[first] == []


def test_revert_of_a_revert_labels_the_revert(repo: Path) -> None:
    first, second = _bumps(repo)
    revert = _commit(repo, 25, 'Revert "Bump the lockfile" (#4)', "1\n")
    reapply = _commit(repo, 30, 'Revert "Revert "Bump the lockfile"" (#5)', "2\n")

    labels = _l1(repo)

    assert labels[revert] == [reapply[:12]]
    assert labels[second] == [revert[:12]]
    assert labels[first] == []
    assert labels[reapply] == []


def test_revert_quoting_an_unknown_title_labels_nothing(repo: Path) -> None:
    _bumps(repo)
    _commit(repo, 25, 'Revert "Something never merged" (#4)', "1\n")

    assert all(not by for by in _l1(repo).values())


def test_revert_never_labels_a_pr_merged_after_it(repo: Path) -> None:
    _commit(repo, 0, "Initial (#1)", "0\n")
    _commit(repo, 5, 'Revert "Bump the lockfile" (#2)', "1\n")
    later = _commit(repo, 10, "Bump the lockfile (#3)", "2\n")

    assert _l1(repo)[later] == []
