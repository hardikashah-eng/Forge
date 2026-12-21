"""``forge propose-demotions``: turn the proof's verdicts into a policy block to review."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

from forge import demotion, policy


def add_parsers(sub: Any) -> None:
    """Register ``forge propose-demotions``."""
    p = sub.add_parser(
        "propose-demotions",
        help="Print the policy block that stops dimensions that don't beat PR size from gating",
    )
    p.add_argument("verdicts", type=Path, help="dimension-verdicts.json from forge proof-report")
    p.add_argument("--repo", type=Path, default=Path("."),
                   help="checkout whose .forge/policy.yaml is updated in the output")  # fmt: skip


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge propose-demotions``; None for other commands. Never writes the policy."""
    if args.command != "propose-demotions":
        return None
    try:
        verdicts = demotion.load_verdicts(args.verdicts)
        current = policy.load(args.repo).policy
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    proposed = demotion.propose(verdicts, current)
    changed = [
        f"{i} {'demoted' if settings.informational else 'restored'}"
        for i, settings in sorted(proposed.items())
        if settings.informational != demotion.demoted(i, current)
    ]
    print(demotion.to_yaml(proposed), end="")
    print(f"forge: {', '.join(changed) or 'no change'}; to apply, replace `dimensions:` in "
          ".forge/policy.yaml in a reviewed PR", file=sys.stderr)  # fmt: skip
    return 0
