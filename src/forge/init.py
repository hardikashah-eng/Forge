"""``forge init``: set up Forge in a repository with one pinned workflow and a starter policy.

It writes two files and changes nothing else:

- ``.github/workflows/forge.yml``: a ten-line caller of Forge's reusable Lite workflow, pinned
  to one Forge commit (the ``uses:`` ref and the version it installs are the same SHA);
- ``.forge/policy.yaml``: shadow mode by default (scorecards are posted, nothing is held), or
  enforce with ``--enforce``.

Nothing is copied from Forge's own workflows, so there is nothing to keep in sync: moving to a
newer Forge is changing one SHA. An existing file is never overwritten unless ``force``.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

FORGE_REPO = "hardikashah-eng/Forge"
REUSABLE = ".github/workflows/lite.yml"
WORKFLOW = Path(".github/workflows/forge.yml")
POLICY = Path(".forge/policy.yaml")
_SHA = re.compile(r"[0-9a-f]{40}")

WORKFLOW_TEMPLATE = """\
# Forge Lite: Compliance (lint, types, format, test integrity) and Scope on every pull request.
# Written by `forge init`. To upgrade, change both SHAs to a newer Forge commit.
name: Forge

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]

permissions: {{}}

jobs:
  forge:
    permissions:
      contents: read
      pull-requests: write # the scorecard comment
    uses: {repo}/{reusable}@{ref}
    with:
      forge-ref: {ref}
"""

POLICY_TEMPLATE = """\
# Forge policy, read from the target branch (https://github.com/{repo}).
# Written by `forge init`. Everything not set here uses Forge's defaults: see docs/default-gates.md.
version: 1
gate:
  # shadow: post every scorecard, never fail the check. Switch to enforce when they look right.
  mode: {mode}
"""


class InitError(ValueError):
    pass


def latest_ref(remote: str = f"https://github.com/{FORGE_REPO}") -> str:
    """The commit at the tip of Forge's main branch (network)."""
    try:
        out = subprocess.run(["git", "ls-remote", remote, "refs/heads/main"], check=True,
                             capture_output=True, text=True, timeout=30).stdout  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        raise InitError(f"couldn't read {remote}: {exc}; pass --forge-ref <sha>") from exc
    sha = out.split()[0] if out.split() else ""
    if not _SHA.fullmatch(sha):
        raise InitError(f"no main branch at {remote}; pass --forge-ref <sha>")
    return sha


def render(ref: str, enforce: bool = False) -> dict[Path, str]:
    """The files ``forge init`` writes, by path relative to the repository root."""
    if not _SHA.fullmatch(ref):
        raise InitError(f"--forge-ref must be a full 40-character commit SHA, not {ref!r}")
    return {
        WORKFLOW: WORKFLOW_TEMPLATE.format(repo=FORGE_REPO, reusable=REUSABLE, ref=ref),
        POLICY: POLICY_TEMPLATE.format(repo=FORGE_REPO, mode="enforce" if enforce else "shadow"),
    }


def write(repo: Path, ref: str, enforce: bool = False, force: bool = False) -> list[Path]:
    """Write the files; InitError (writing nothing) if one exists and ``force`` is off."""
    files = render(ref, enforce)
    existing = [p for p in files if (repo / p).exists()]
    if existing and not force:
        names = ", ".join(str(p) for p in existing)
        raise InitError(f"{names} already exist; review them, or rerun with --force")
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    return list(files)
