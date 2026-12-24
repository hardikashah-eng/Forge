"""``forge proof-report``: pool replay results into the published proof report."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import calibrate, proof


def add_parsers(sub: Any) -> None:
    """Register ``forge proof-report``."""
    help_text = "Pool `forge replay` results: per-dimension AUC vs size, and verdicts"
    p = sub.add_parser("proof-report", help=help_text)
    p.add_argument("rows", nargs="+", type=Path, help="backtest.jsonl files from forge replay")
    p.add_argument("--budget", type=calibrate.budget_arg, default=0.2,
                   help="review budget for calibration, e.g. 0.2")  # fmt: skip
    p.add_argument("--out", type=Path, default=Path("proof"))
    cov = sub.add_parser("proof-coverage", help="Planned vs scored PRs per repo, as markdown")
    cov.add_argument("root", type=Path, help="directory holding one folder per replay shard")


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge proof-report``; None for other commands."""
    if args.command == "proof-coverage":
        try:
            table = proof.coverage(args.root)
        except proof.CoverageInputError as exc:
            print(f"forge: {exc}", file=sys.stderr)
            return 2
        print(table, end="")
        return 0
    if args.command != "proof-report":
        return None
    rows = proof.load(args.rows)
    if not rows:
        print("forge: no rows in those files", file=sys.stderr)
        return 2
    result = proof.build(rows, args.budget)
    path = proof.write(result, args.out)
    gating = [d.id for d in result.dimensions if d.verdict == "gating"]
    print(f"forge: {result.rows} PRs from {len(result.repos)} repos; dimensions that beat "
          f"size: {', '.join(gating) or 'none'}; report at {path}", file=sys.stderr)  # fmt: skip
    return 0
