"""``forge data-secrets`` and the scorecard section: secret-looking values a PR adds in
notebooks, env files, fixtures, HTTP captures and other data files. Shown, never scored,
gated or fingerprinted. See docs/data-secrets.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import data_secrets
from forge.gitutil import GitError

COMMAND = "data-secrets"


def add_parsers(sub: Any) -> None:
    """Register ``forge data-secrets``."""
    p = sub.add_parser(
        COMMAND,
        description="Reads git only; runs nothing from the PR and never prints a value. "
        "Informational: exits 0 unless --fail-on asks otherwise.",
        help="List secret-looking values a PR adds in notebooks, env files and fixtures",
    )
    p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--no-merge-base", action="store_true",
                   help="compare with --base itself, not its merge base with --head")  # fmt: skip
    p.add_argument("--json", action="store_true", help="print the report as JSON")
    p.add_argument("--fail-on", choices=("none", "any"), default="none",
                   help="exit 1 when the PR adds any (for a local or pre-push check; "
                   "the Forge gate never reads it)")  # fmt: skip


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge data-secrets``; None for other commands."""
    if args.command != COMMAND:
        return None
    try:
        report = data_secrets.collect(args.repo, args.base, args.head,
                                      merge_base=not args.no_merge_base)  # fmt: skip
    except GitError as exc:
        sys.stderr.write(f"forge: {exc}\n")
        return 2
    line = data_secrets.summary(report)
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(data_secrets.markdown(report) or f"forge: data secrets: {line}")
    sys.stderr.write(f"forge: data secrets: {line}\n")
    return 1 if args.fail_on == "any" and report.added else 0


def add_score_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-data-secrets", action="store_true",
                        help="leave out the section on secrets in data files")  # fmt: skip


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """The data-secrets section, only when the PR adds some. Never part of the score."""
    if getattr(args, "no_data_secrets", False) or not hasattr(args, "repo"):
        return ""
    try:
        report = data_secrets.collect(args.repo, card.base, card.head, merge_base=False)
    except (GitError, OSError, ValueError) as exc:  # evidence only: never fail scoring
        sys.stderr.write(f"forge: data secrets not listed: {exc}\n")
        return ""
    return data_secrets.markdown(report)
