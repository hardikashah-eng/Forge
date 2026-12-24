"""``git diff`` patches whose text doesn't depend on the machine's git config.

The patch text that scores are read from (hunk headers, ``+++ b/<path>`` lines) is
shaped by settings a laptop has and CI doesn't: ``color.diff=always`` puts escape codes
in front of every ``@@``; ``diff.external``, ``GIT_EXTERNAL_DIFF`` or a ``textconv``
driver replace the patch; ``diff.interHunkContext`` merges nearby hunks so unchanged
lines read as changed; ``GIT_DIFF_OPTS=--unified=N`` overrides ``-U0``; ``diff.noprefix``
or ``diff.mnemonicPrefix`` drop the ``a/`` and ``b/`` prefixes; ``diff.algorithm`` and
``diff.indentHeuristic`` move hunk boundaries. Every option here is pinned to git's
documented default, so the same two commits give the same patch everywhere.

Only patch-text readers use this. Name and ``--numstat`` listings have their own
readers.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

# Options given to ``git`` itself, before the ``diff`` subcommand.
GIT_OPTIONS = (
    "-c", "core.quotePath=false",  # non-ASCII paths as UTF-8, not octal escapes
)  # fmt: skip

# Options given to ``git diff``. Each overrides a config key or environment variable.
DIFF_OPTIONS = (
    "--no-ext-diff",  # diff.external, GIT_EXTERNAL_DIFF, diff.<driver>.command
    "--no-textconv",  # diff.<driver>.textconv from any .gitattributes
    "--no-color",  # color.diff, color.ui
    "--no-relative",  # diff.relative
    "--src-prefix=a/",  # diff.noprefix, diff.mnemonicPrefix, diff.srcPrefix
    "--dst-prefix=b/",  # diff.noprefix, diff.mnemonicPrefix, diff.dstPrefix
    "--diff-algorithm=myers",  # diff.algorithm
    "--indent-heuristic",  # diff.indentHeuristic
    "--inter-hunk-context=0",  # diff.interHunkContext
    "--submodule=short",  # diff.submodule
)

# Environment variables that change a patch and have no command-line override.
DROPPED_ENV = ("GIT_DIFF_OPTS", "GIT_EXTERNAL_DIFF")


def command(repo: Path, *args: str) -> list[str]:
    """The full ``git diff`` command line: pinned options, then ``args``."""
    return ["git", "-C", str(repo), *GIT_OPTIONS, "diff", *DIFF_OPTIONS, *args]


def environment() -> dict[str, str]:
    """This process's environment without the variables that change a patch."""
    return {k: v for k, v in os.environ.items() if k not in DROPPED_ENV}


def patch(repo: Path, *args: str) -> str:
    """``git diff <args>`` with every patch-shaping option pinned.

    ``args`` are the caller's own options (``-U0``, ``--no-renames``), revisions and
    pathspecs. Raises :class:`subprocess.CalledProcessError` if git fails. Output is
    decoded as UTF-8 with undecodable bytes replaced, whatever the locale.
    """
    return subprocess.run(
        command(repo, *args),
        capture_output=True,
        check=True,
        encoding="utf-8",
        errors="replace",
        env=environment(),
    ).stdout
