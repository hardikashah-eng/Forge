"""Append-only checks: files that exist at a base revision may not change or disappear.

Locked specs, qualification suites and the agent registry all follow the same rule: a
merged file is evidence, so a correction is a new file (a new version or a new entry),
never an edit.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=False)  # fmt: skip


def changed_locked_files(
    repo: Path,
    base: str,
    head: str,
    roots: list[str],
    locked: Callable[[str], bool] = lambda path: True,
    may_append: Callable[[str], bool] = lambda path: False,
) -> list[str]:
    """Every locked file under ``roots`` at ``base`` that ``head`` edited or deleted.

    Files where ``may_append`` is true may grow at the end (a JSON-lines log), but the
    lines already there must stay exactly as they were.
    """
    listing = _git(repo, "ls-tree", "-r", "--format=%(objectname) %(path)", base, "--", *roots)
    if listing.returncode != 0:
        raise RuntimeError(f"cannot list {', '.join(roots)} at {base}: {listing.stderr.strip()}")
    violations: list[str] = []
    for line in listing.stdout.splitlines():
        blob, path = line.split(" ", 1)
        if not locked(path):
            continue
        after = _git(repo, "rev-parse", "--verify", "--quiet", f"{head}:{path}")
        if after.returncode != 0:
            violations.append(f"{path} was deleted")
        elif after.stdout.strip() != blob:
            if may_append(path):
                before = _git(repo, "show", f"{base}:{path}").stdout
                now = _git(repo, "show", f"{head}:{path}").stdout
                if now.startswith(before):
                    continue
                violations.append(f"{path} changed lines that were already recorded")
            else:
                violations.append(f"{path} was modified")
    return violations
