"""``forge config-suppressions`` and the scorecard section: suppressions a PR sets in tool
configs (ruff ``per-file-ignores``, ESLint rules ``"off"``, ``strict: false`` in
``tsconfig.json``, ``.clang-tidy`` ``-checks``, mypy ``ignore_errors``, Cargo ``allow``…).
Shown, never scored, gated or fingerprinted. See docs/config-suppressions.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import config_suppressions
from forge.gitutil import GitError

FAIL_ON = ("none", "compliance", "security", "any")


def add_parsers(sub: Any) -> None:
    """Register ``forge config-suppressions``."""
    p = sub.add_parser(
        "config-suppressions",
        help="List settings a PR loosens in tool configs (ignores, rules off, strict off…)",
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
                   help="exit 1 when the PR loosens a setting Forge's own Compliance run "
                   "reads, a security setting, or anything (default: none)")  # fmt: skip


def failing(
    report: config_suppressions.Report, fail_on: str
) -> list[config_suppressions.Loosening]:
    """The loosenings that ``--fail-on`` counts."""
    if fail_on == "any":
        return list(report.loosened)
    if fail_on == "compliance":
        return [x for x in report.loosened if x.reaches == "compliance"]
    if fail_on == "security":
        return [x for x in report.loosened if x.category == "security"]
    return []


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge config-suppressions``; None for other commands."""
    if args.command != "config-suppressions":
        return None
    try:
        report = config_suppressions.collect(args.repo, args.base, args.head,
                                             merge_base=not args.no_merge_base)  # fmt: skip
    except GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        text = config_suppressions.markdown(report)
        print(text or f"forge: config suppressions: {config_suppressions.summary(report)}")
    print(f"forge: config suppressions: {config_suppressions.summary(report)}", file=sys.stderr)
    return 1 if failing(report, args.fail_on) else 0


def add_score_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-config-suppressions", action="store_true",
                        help="leave out the section listing settings the PR loosens in "
                        "tool configs")  # fmt: skip


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """The config-suppressions section, only when there is something to show."""
    if getattr(args, "no_config_suppressions", False) or not hasattr(args, "repo"):
        return ""
    try:
        report = config_suppressions.collect(args.repo, card.base, card.head, merge_base=False)
    except (GitError, OSError, ValueError) as exc:  # evidence only: never fail scoring
        print(f"forge: config suppressions not listed: {exc}", file=sys.stderr)
        return ""
    return config_suppressions.markdown(report)
