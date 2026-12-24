"""Append-only checks: files that exist at a base revision may not change or disappear.

Locked specs, qualification suites and the agent registry all follow the same rule: a
merged file is evidence, so a correction is a new file (a new version or a new entry),
never an edit.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    # Bytes, not text: file names may not be UTF-8, and text mode would turn a recorded
    # "\r\n" into "\n" before the append check compares the old lines.
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)


def _blob(repo: Path, sha: str) -> bytes:
    return _git(repo, "cat-file", "blob", sha).stdout


def _appends_only(before: bytes, now: bytes) -> bool:
    """True when ``now`` is ``before`` with whole lines added at the end.

    Every line already in ``before`` must stay byte-identical as a full line, so when
    ``before`` doesn't end in a newline the addition has to start with one; otherwise a
    change could extend the last recorded line in place.
    """
    if not now.startswith(before):
        return False
    added = now[len(before) :]
    return not before or not added or before.endswith(b"\n") or added.startswith((b"\n", b"\r\n"))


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
    # -z and the default "<mode> <type> <object>\t<path>" records: otherwise git quotes
    # non-ASCII and other unusual names ("caf\303\251"), and the quoted name then looks
    # deleted at head. (git 2.43 still quotes %(path) under --format, even with -z.)
    listing = _git(repo, "ls-tree", "-r", "-z", base, "--", *roots)
    if listing.returncode != 0:
        stderr = listing.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"cannot list {', '.join(roots)} at {base}: {stderr}")
    violations: list[str] = []
    for record in listing.stdout.split(b"\0"):
        if not record:
            continue
        meta, raw_path = record.split(b"\t", 1)
        blob, path = meta.split()[2].decode("ascii"), os.fsdecode(raw_path)
        if not locked(path):
            continue
        after = _git(repo, "rev-parse", "--verify", "--quiet", f"{head}:{path}")
        now_blob = after.stdout.decode("ascii", "replace").strip()
        if after.returncode != 0:
            violations.append(f"{path} was deleted")
        elif now_blob != blob:
            if may_append(path):
                if _appends_only(_blob(repo, blob), _blob(repo, now_blob)):
                    continue
                violations.append(f"{path} changed lines that were already recorded")
            else:
                violations.append(f"{path} was modified")
    return violations
