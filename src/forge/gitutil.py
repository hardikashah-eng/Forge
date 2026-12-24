"""Read-only git helpers: resolve revisions, list changed files and export trees."""

from __future__ import annotations

import subprocess
import tarfile
from pathlib import Path


class GitError(RuntimeError):
    pass


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout


def resolve(repo: Path, rev: str) -> str:
    return _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()


def merge_base(repo: Path, base: str, head: str) -> str:
    return _git(repo, "merge-base", base, head).strip()


def changed_files(repo: Path, base: str, head: str) -> list[str]:
    """Files added, copied, modified, renamed or type-changed between base and head."""
    return _paths(
        repo, "diff", "-z", "--name-only", "--no-renames", "--diff-filter=ACMRT", base, head
    )


def deleted_files(repo: Path, base: str, head: str) -> list[str]:
    return _paths(repo, "diff", "-z", "--name-only", "--no-renames", "--diff-filter=D", base, head)


def _paths(repo: Path, *args: str) -> list[str]:
    """Paths a ``-z`` git command lists, as they are on disk.

    Without ``-z`` git C-quotes any path with a non-ASCII byte, a quote, a backslash or a
    control character (``"caf\\303\\251.py"``), so the name matched no language and the
    file went unchecked. ``-z`` gives raw, NUL-separated paths.
    """
    return sorted(path for path in _git(repo, *args).split("\0") if path)


def exists_at(repo: Path, rev: str, path: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{rev}:{path}"],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def export_tree(repo: Path, rev: str, dest: Path) -> Path:
    """Write the full tree at ``rev`` into ``dest`` (no .git), so checks see a clean checkout."""
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest.with_suffix(".tar")
    _git(repo, "archive", "--format=tar", "-o", str(archive), rev)
    with tarfile.open(archive) as tar:
        tar.extractall(dest, filter="data")
    archive.unlink()
    return dest


def run_git(repo: Path, *args: str) -> str:
    """Run a git command in ``repo`` and return its stdout (raises GitError on failure)."""
    return _git(repo, *args)
