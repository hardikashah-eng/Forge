"""Output files of long-running commands: checked before the run, written without a traceback.

``forge coverage-map``, ``forge mutate`` and ``forge fluff-groups --json`` run the PR's tests
or parse its trees for minutes before they write anything. ``check`` creates the output's
directory and catches a path that can't be written *before* that work starts, so a typo in
``--out`` costs a second, not the whole run. ``write`` reports a failed write as a message
instead of raising.
"""

from __future__ import annotations

import os
from pathlib import Path


def check(path: Path) -> str | None:
    """Why ``path`` can't be written as an output file, or None once its directory exists.

    Creates missing parent directories, as the other commands that write files do.
    """
    if path.is_dir():
        return f"{path}: is a directory; give a file name"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return f"{path}: can't create its directory: {exc.strerror or exc}"
    if not os.access(path.parent, os.W_OK | os.X_OK):
        return f"{path}: its directory isn't writable"
    if path.exists() and not os.access(path, os.W_OK):
        return f"{path}: isn't writable"
    return None


def write(path: Path, text: str) -> str | None:
    """Write ``text`` to ``path`` (UTF-8); a message saying why it failed, or None."""
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        return f"{path}: can't write it: {exc.strerror or exc}"
    return None
