"""``forge suppressions`` and the scorecard section: inline suppressions the PR adds
(``# noqa``, ``# type: ignore``, ``// eslint-disable``, ``NOLINT``, ``# nosec``,
``nosemgrep``…). Shown, never scored, gated or fingerprinted. See docs/suppressions.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import suppressions
from forge.gitutil import GitError

FAIL_ON = ("none", "security", "blanket", "any")


def add_parsers(sub: Any) -> None:
    """Register ``forge suppressions``."""
    p = sub.add_parser(
        "suppressions",
        help="List the inline suppressions (noqa, type: ignore, eslint-disable, nosec…) a PR adds",
        description="Reads git only; runs nothing from the PR. Informational: the exit code is "
        "0 unless --fail-on asks otherwise.",
    )
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--no-merge-base", action="store_true",
                   help="compare with --base itself, not its merge base with --head")  # fmt: skip
    p.add_argument("--json", action="store_true", help="print the full report as JSON")
    p.add_argument("--fail-on", choices=FAIL_ON, default="none",
                   help="exit 1 when the PR adds a security suppression, a blanket one "
                   "(no rule named) or any but formatter markers (default: none)")  # fmt: skip


def failing(report: suppressions.Report, fail_on: str) -> list[suppressions.Suppression]:
    """The added suppressions that ``--fail-on`` counts."""
    if fail_on == "any":
        return suppressions.reviewable(report)
    if fail_on == "security":
        return [s for s in report.added if s.category == "security"]
    if fail_on == "blanket":
        return [s for s in report.added if s.blanket]
    return []


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge suppressions``; None for other commands."""
    if args.command != "suppressions":
        return None
    try:
        report = suppressions.collect(args.repo, args.base, args.head,
                                      merge_base=not args.no_merge_base)  # fmt: skip
    except GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        text = suppressions.markdown(report)
        print(text or f"forge: suppressions: {suppressions.summary(report)}")
    print(f"forge: suppressions: {suppressions.summary(report)}", file=sys.stderr)
    return 1 if failing(report, args.fail_on) else 0


def add_score_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-suppressions", action="store_true",
                        help="leave out the section listing suppressions the PR adds")  # fmt: skip


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """The suppressions section, only when the PR adds some. Never part of the score."""
    if getattr(args, "no_suppressions", False) or not hasattr(args, "repo"):
        return ""
    try:
        report = suppressions.collect(args.repo, card.base, card.head, merge_base=False)
    except (GitError, OSError, ValueError) as exc:  # evidence only: never fail scoring
        print(f"forge: suppressions not listed: {exc}", file=sys.stderr)
        return ""
    return suppressions.markdown(report)
