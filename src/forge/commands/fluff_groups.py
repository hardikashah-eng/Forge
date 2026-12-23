"""``forge fluff-groups``: how the PR's added code splits into the groups the fluff removal
test will take out (FRG-06b). Reads the trees only, runs nothing, scores nothing. See
docs/fluff-groups.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import fluffgroups, outfile
from forge.context import open_context
from forge.gitutil import GitError


def add_parsers(sub: Any) -> None:
    """Register ``forge fluff-groups``."""
    p = sub.add_parser(
        "fluff-groups",
        help="Group the PR's added code on the syntax tree (fluff input; informational)",
        description="Prints the groups of added code the fluff removal test will take out: "
        "a new unit with its call sites, else the added lines per function or per file. "
        "Parses the trees only; never runs the PR's code and never changes a score.",
    )
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--policy-ref", help="trusted revision for .forge/ (default: --base)")
    p.add_argument("--json", type=Path, help="also write the groups as JSON here")


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge fluff-groups``; None for other commands."""
    if args.command != "fluff-groups":
        return None
    if args.json is not None and (problem := outfile.check(args.json)):
        print(f"forge: --json {problem}", file=sys.stderr)
        return 2
    try:
        with open_context(args.repo, args.base, args.head, args.policy_ref) as ctx:
            report = fluffgroups.collect(ctx)
    except GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    print(fluffgroups.markdown(report), end="")
    if args.json is not None and (
        problem := outfile.write(args.json, report.model_dump_json(indent=2))
    ):
        print(f"forge: --json {problem}", file=sys.stderr)
        return 2
    print(f"forge: fluff groups: {fluffgroups.summary(report)}", file=sys.stderr)
    return 0
