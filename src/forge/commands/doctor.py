"""``forge doctor``: check a repository's Forge setup and print the fixes. Never gated."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from forge import doctor, gitutil


def add_parsers(sub: Any) -> None:
    """Register ``forge doctor``."""
    p = sub.add_parser("doctor", help="Check this repository's Forge setup (read-only)")
    p.add_argument("--repo", type=Path, default=Path("."), help="git checkout to read")
    p.add_argument("--rev", default=None,
                   help="trusted revision to read (default: origin/HEAD, else HEAD)")  # fmt: skip
    p.add_argument("--branch", default=None,
                   help="branch whose required checks to read (default: from --rev)")  # fmt: skip
    p.add_argument("--repository", default=None,
                   help="owner/name; with a token, also reads the required checks")  # fmt: skip
    p.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    p.add_argument("--strict", action="store_true",
                   help="exit 1 when any check fails (default: always 0)")  # fmt: skip


def _setup(args: argparse.Namespace) -> doctor.Setup:
    rev, branch = doctor.default_rev(args.repo)
    if args.rev:
        rev, branch = args.rev, args.rev.split("/", 1)[-1] if "/" in args.rev else args.rev
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    return doctor.Setup(args.repo, rev, args.branch or branch,
                        repository=args.repository, token=token)  # fmt: skip


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge doctor``; None for other commands."""
    if args.command != "doctor":
        return None
    try:
        setup = _setup(args)
        gitutil.resolve(setup.repo, setup.rev)
    except gitutil.GitError as exc:
        print(f"forge doctor: {exc}", file=sys.stderr)
        return 2
    checks = doctor.run(setup)
    print(doctor.to_json(checks, setup) if args.json else doctor.markdown(checks, setup), end="")
    failed = any(c.status == "fail" for c in checks)
    return 1 if failed and args.strict else 0
