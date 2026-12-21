"""``forge review-history``: fetch merged PRs' reviews for the R1 outcome label."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from forge import review_history


def add_parsers(sub: Any) -> None:
    """Register ``forge review-history``."""
    help_text = "Fetch merged PRs' reviews (for the R1 changes-requested label)"
    p = sub.add_parser("review-history", help=help_text)
    p.add_argument("repository", help="owner/name on GitHub")
    p.add_argument("--limit", type=int, default=1000, help="most recently updated merged PRs")
    p.add_argument("--out", type=Path, default=Path("review-history.jsonl"))


def add_review_option(parser: argparse.ArgumentParser) -> None:
    """``--review-history`` for commands that label outcomes."""
    parser.add_argument("--review-history", type=Path,
                        help="file from `forge review-history`; adds R1 labels")  # fmt: skip


def load_option(args: argparse.Namespace) -> dict[str, review_history.Review] | None:
    path = getattr(args, "review_history", None)
    return review_history.load(path) if path else None


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge review-history``; None for other commands."""
    if args.command != "review-history":
        return None
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("forge: set GITHUB_TOKEN to read pull request reviews", file=sys.stderr)
        return 2
    records = review_history.fetch_github(token, args.repository, args.limit)
    review_history.save(records, args.out)
    sent_back = sum(r.sent_back for r in records)
    print(f"forge: {len(records)} merged PRs ({sent_back} sent back) written to {args.out}",
          file=sys.stderr)  # fmt: skip
    return 0
