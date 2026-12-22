"""Read-only git helpers: resolve revisions, list changed files and export trees."""

from __future__ import annotations

import os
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
    out = _git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=ACMRT", base, head)
    return sorted(line for line in out.splitlines() if line)


def deleted_files(repo: Path, base: str, head: str) -> list[str]:
    out = _git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=D", base, head)
    return sorted(line for line in out.splitlines() if line)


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


def literal_pathspec(path: str) -> str:
    """``path`` as a git pathspec that matches that one file name and nothing else.

    Git reads every path after ``--`` as a pattern: ``app/[id].tsx`` also matches
    ``app/i.tsx`` and ``app/d.tsx``, ``*.py`` matches every Python file, and a name that
    starts with ``:`` is read as pathspec magic (``:x.py`` means ``x.py``). Passing such a
    name to ``git diff`` or ``git log -- <path>`` quietly mixes in other
    files' hunks and history. ``:(literal)`` turns all of that off for this one path.

    When ``GIT_LITERAL_PATHSPECS`` is set, git already reads every path literally and
    would read the ``:(literal)`` prefix as part of the name, so the path is returned as
    it is.
    """
    if _env_bool(os.environ.get("GIT_LITERAL_PATHSPECS")):
        return path
    return f":(literal){path}"


def _env_bool(value: str | None) -> bool:
    """A boolean environment variable the way git reads one (unset or empty is false)."""
    if value is None:
        return False
    word = value.strip().lower()
    if word in ("true", "yes", "on"):
        return True
    if word in ("", "false", "no", "off"):
        return False
    try:
        return int(word) != 0
    except ValueError:
        return False  # git refuses the value outright; nothing we pass would work
