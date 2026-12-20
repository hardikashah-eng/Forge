"""``forge ci-history``: fetch default-branch CI results for the L4 outcome label."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from forge import ci_history


def add_parsers(sub: Any) -> None:
    """Register ``forge ci-history``."""
    p = sub.add_parser("ci-history", help="Fetch CI results on the default branch (for L4)")
    p.add_argument("repository", help="owner/name on GitHub")
    p.add_argument("--branch", default="main")
    p.add_argument("--workflow", help="only this workflow (by name); default: all")
    p.add_argument("--pages", type=int, default=30, help="pages of 100 runs to read")
    p.add_argument("--out", type=Path, default=Path("ci-history.jsonl"))


def add_outcome_options(parser: argparse.ArgumentParser) -> None:
    """``--ci-history`` and ``--fixed-forward-days`` for commands that label outcomes."""
    parser.add_argument("--ci-history", type=Path,
                        help="file from `forge ci-history`; adds L4 broke-main labels")  # fmt: skip
    parser.add_argument("--fixed-forward-days", type=int, default=7,
                        help="fix window for the fixed-forward label (0: off)")  # fmt: skip


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge ci-history``; None for other commands."""
    if args.command != "ci-history":
        return None
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("forge: set GITHUB_TOKEN to read Actions runs", file=sys.stderr)
        return 2
    results = ci_history.fetch_github(token, args.repository, args.branch, args.pages,
                                      args.workflow)  # fmt: skip
    ci_history.save(results, args.out)
    failed = sum(v == "failure" for v in results.values())
    print(f"forge: {len(results)} commits ({failed} failed) written to {args.out}",
          file=sys.stderr)  # fmt: skip
    return 0
