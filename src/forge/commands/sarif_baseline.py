"""``forge sarif-baseline`` and ``forge score --base-sarif``: findings new in the PR.

Compares the trusted head scan (``--sarif``) with a scan of the merge base by the same job,
lists where that baseline and Security's line rule disagree, and checks the commit each
report says it scanned. Shown only: never part of a score, a gate or the fingerprint.
See docs/sarif-baseline.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import gitutil, sarifbase


def add_parsers(sub: Any) -> None:
    """Register ``forge sarif-baseline``."""
    help_text = "Which SARIF findings are new in a PR, from a scan of its base"
    p = sub.add_parser("sarif-baseline", help=help_text)
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--no-merge-base", action="store_true",
                   help="compare with --base itself, not its merge base with --head")  # fmt: skip
    p.add_argument("--base-sarif", type=Path, nargs="+", required=True,
                   help="the trusted job's reports for the base commit")  # fmt: skip
    p.add_argument("--head-sarif", type=Path, nargs="+", required=True,
                   help="the trusted job's reports for the head commit")  # fmt: skip
    p.add_argument("--json", action="store_true", help="print the comparison as JSON")
    p.add_argument("--require-revision", action="store_true",
                   help="exit 1 when a report doesn't say it scanned its commit")  # fmt: skip


def _base_commit(repo: Path, base: str, head: str, merge_base: bool) -> str:
    target = gitutil.resolve(repo, base)
    return gitutil.merge_base(repo, target, gitutil.resolve(repo, head)) if merge_base else target


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge sarif-baseline``; None for other commands."""
    if args.command != "sarif-baseline":
        return None
    try:
        base = _base_commit(args.repo, args.base, args.head, not args.no_merge_base)
        result = sarifbase.compare(args.repo, base, args.head, args.base_sarif, args.head_sarif)
    except (sarifbase.ReportError, gitutil.GitError) as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(result.model_dump_json(indent=2))
    else:
        print(sarifbase.markdown(result), end="")
    unproven = [r.name for r in result.reports if r.revision != "match"]
    if args.require_revision and unproven:
        print(f"forge: not shown to be a scan of its commit: {', '.join(unproven)}",
              file=sys.stderr)  # fmt: skip
        return 1
    return 0


def add_score_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base-sarif", type=Path, nargs="+",
                        help="SARIF from a scan of the merge base; with --sarif, shows which "
                             "findings are new (never scored)")  # fmt: skip


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """The baseline section of the scorecard, when both scans were given."""
    base_reports = getattr(args, "base_sarif", None)
    head_reports = getattr(args, "sarif", None)
    if not base_reports or not head_reports:
        return ""
    try:
        result = sarifbase.compare(args.repo, card.base, card.head, base_reports, head_reports)
    except (sarifbase.ReportError, gitutil.GitError) as exc:
        return f"\n### Security baseline (shown only, not scored)\n\nNot compared: {exc}\n"
    return "\n" + sarifbase.markdown(result)
