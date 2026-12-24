"""``forge ci-history`` and ``forge review-history``: fetch the GitHub history that the
L4 (broke main) and R1 (sent back in review) outcome labels read."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

from forge import ci_history, review_history


def add_parsers(sub: Any) -> None:
    """Register ``forge ci-history`` and ``forge review-history``."""
    ci = sub.add_parser("ci-history", help="Fetch CI results on the default branch (for L4)")
    ci.add_argument("--branch", default="main")
    ci.add_argument("--workflow", help="only this workflow (by name); default: all")
    ci.add_argument("--pages", type=int, default=30, help="pages of 100 runs to read")
    rv = sub.add_parser("review-history", help="Fetch merged PRs' reviews (for the R1 label)")
    rv.add_argument("--limit", type=int, default=1000, help="most recently updated merged PRs")
    for p, name in ((ci, "ci-history"), (rv, "review-history")):
        p.add_argument("repository", help="owner/name on GitHub")
        p.add_argument("--out", type=Path, default=Path(f"{name}.jsonl"))


def add_outcome_options(parser: argparse.ArgumentParser) -> None:
    """``--ci-history`` and ``--fixed-forward-days`` for commands that label outcomes."""
    parser.add_argument("--ci-history", type=Path,
                        help="file from `forge ci-history`; adds L4 broke-main labels")  # fmt: skip
    parser.add_argument("--fixed-forward-days", type=int, default=7,
                        help="fix window for the fixed-forward label (0: off)")  # fmt: skip
    add_review_option(parser)


def add_review_option(parser: argparse.ArgumentParser) -> None:
    """``--review-history`` for commands that label outcomes."""
    parser.add_argument("--review-history", type=Path,
                        help="file from `forge review-history`; adds R1 labels")  # fmt: skip


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge ci-history`` or ``forge review-history``; None for other commands."""
    if args.command not in ("ci-history", "review-history"):
        return None
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print(f"forge: set GITHUB_TOKEN to read the {args.command}", file=sys.stderr)
        return 2
    try:
        if args.command == "ci-history":
            results = ci_history.fetch_github(token, args.repository, args.branch, args.pages,
                                              args.workflow)  # fmt: skip
        else:
            records = review_history.fetch_github(token, args.repository, args.limit)
    except HTTPError as exc:
        print(_redact(f"forge: GitHub answered HTTP {exc.code} for {args.repository}: "
                      f"{_reason(exc)}", token), file=sys.stderr)  # fmt: skip
        return 2
    except (URLError, TimeoutError) as exc:
        reason = getattr(exc, "reason", None) or exc
        print(_redact(f"forge: could not reach GitHub for {args.repository}: {reason}", token),
              file=sys.stderr)  # fmt: skip
        return 2
    if args.command == "ci-history":
        ci_history.save(results, args.out)
        flagged = sum(v == "failure" for v in results.values())
        what = f"{len(results)} commits ({flagged} failed)"
    else:
        review_history.save(records, args.out)
        what = f"{len(records)} merged PRs ({sum(r.sent_back for r in records)} sent back)"
    print(f"forge: {what} written to {args.out}", file=sys.stderr)
    return 0


def _reason(exc: HTTPError) -> str:
    """One line: the status's reason phrase, plus GitHub's own ``message`` when it adds one."""
    reason = str(exc.reason or "").strip() or "no reason given"
    try:
        body = json.loads(exc.read() or b"null")
    except (OSError, ValueError, AttributeError):
        body = None
    message = body.get("message") if isinstance(body, dict) else None
    if isinstance(message, str) and message.strip() and message.strip() != reason:
        reason = f"{reason} ({message.strip()})"
    return " ".join(reason.split())[:300]


def _redact(text: str, token: str) -> str:
    """Never echo the token, even if a server put it in its answer."""
    return text.replace(token, "***") if token else text
