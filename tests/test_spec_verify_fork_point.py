"""``forge spec verify`` judges a PR against the commit it branched from.

A PR that is behind its target didn't delete a spec the target added since, or modify one
the target edited since; an edit or deletion of its own is still caught.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from forge import cli, spec

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=_ENV
    )
    return done.stdout.strip()


def _commit(repo: Path, files: dict[str, str | None], message: str) -> str:
    for rel, text in files.items():
        path = repo / rel
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``main`` with one locked spec, and ``feature`` branched from it with a code change."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _commit(root, {"spec/scoring/x.v1.md": "x v1\n", "src/a.py": "a = 1\n"}, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    _commit(root, {"src/a.py": "a = 2\n"}, "feature work")
    _git(root, "checkout", "-q", "main")
    return root


def _on(repo: Path, branch: str, files: dict[str, str | None], message: str) -> None:
    _git(repo, "checkout", "-q", branch)
    _commit(repo, files, message)
    _git(repo, "checkout", "-q", "main")


def test_a_spec_the_target_added_later_is_not_deleted_by_the_pr(repo: Path) -> None:
    _on(repo, "main", {"spec/scoring/y.v1.md": "y v1\n"}, "new dimension on main")
    assert spec.verify_immutable(repo, "main", "feature") == []


def test_cli_passes_a_pr_that_is_only_behind(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _on(repo, "main", {"spec/scoring/y.v1.md": "y v1\n"}, "new dimension on main")
    code = cli.main(["spec", "verify", "--repo", str(repo), "--base", "main", "--head", "feature"])
    assert code == 0
    assert "y.v1.md was deleted" not in capsys.readouterr().err


def test_a_spec_the_target_edited_later_is_not_modified_by_the_pr(repo: Path) -> None:
    _on(repo, "main", {"spec/scoring/x.v1.md": "x v1, edited before locking\n"}, "edit on main")
    assert spec.verify_immutable(repo, "main", "feature") == []


def test_an_edit_by_a_pr_that_is_behind_is_still_caught(repo: Path) -> None:
    _on(repo, "main", {"spec/scoring/y.v1.md": "y v1\n"}, "new dimension on main")
    _on(repo, "feature", {"spec/scoring/x.v1.md": "x v1, loosened\n"}, "edit the spec")
    assert spec.verify_immutable(repo, "main", "feature") == ["spec/scoring/x.v1.md was modified"]


def test_a_deletion_by_a_pr_that_is_behind_is_still_caught(repo: Path) -> None:
    _on(repo, "main", {"spec/scoring/y.v1.md": "y v1\n"}, "new dimension on main")
    _on(repo, "feature", {"spec/scoring/x.v1.md": None}, "delete the spec")
    assert spec.verify_immutable(repo, "main", "feature") == ["spec/scoring/x.v1.md was deleted"]


def test_a_pr_copy_of_a_spec_the_target_added_later_is_still_caught(repo: Path) -> None:
    _on(repo, "main", {"spec/scoring/y.v1.md": "y v1\n"}, "new dimension on main")
    _on(repo, "feature", {"spec/scoring/y.v1.md": "y v1, other\n"}, "same path, other text")
    assert spec.verify_immutable(repo, "main", "feature") == ["spec/scoring/y.v1.md was modified"]


def test_without_a_merge_base_the_tip_decides(repo: Path) -> None:
    _git(repo, "checkout", "-q", "--orphan", "unrelated")
    _git(repo, "rm", "-rq", "--cached", ".")
    (repo / "spec/scoring/x.v1.md").unlink()
    _commit(repo, {"src/a.py": "a = 3\n"}, "unrelated history")
    _git(repo, "checkout", "-q", "-f", "main")
    assert spec.verify_immutable(repo, "main", "unrelated") == ["spec/scoring/x.v1.md was deleted"]
