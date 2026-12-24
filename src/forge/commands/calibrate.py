"""``forge calibrate``: propose anchors, weights and thresholds from backtest rows."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from forge import calibrate, proof


def add_parsers(sub: Any) -> None:
    p = sub.add_parser(
        "calibrate", help="Fit dimensions on backtest rows and evaluate once on held-out PRs"
    )
    p.add_argument("rows", type=Path, nargs="+", help="backtest.jsonl files (any number of repos)")
    p.add_argument("--budget", type=calibrate.budget_arg, default=0.2,
                   help="share of PRs sent to review, e.g. 0.2")  # fmt: skip
    p.add_argument("--label", choices=["headline", "any"], default="headline",
                   help="headline: reverted or regression-linked; any: also SZZ")  # fmt: skip
    p.add_argument("--min-positives", type=int, default=calibrate.MIN_POSITIVES)
    p.add_argument("--out", type=Path, default=Path("calibration"))


def run(args: argparse.Namespace) -> int | None:
    if args.command != "calibrate":
        return None
    # One row per (repo, PR), as `forge proof-report` reads them: a PR listed in two files
    # (a rerun beside a partial shard, a file named twice) must not count twice.
    rows = proof.load(args.rows)
    if not any(r.signals for r in rows):
        print("forge: these rows have no signal values; re-run forge backtest", file=sys.stderr)
        return 2
    result = calibrate.run(rows, args.budget, args.label, args.min_positives)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "calibration.json").write_text(
        json.dumps(result.model_dump(mode="json"), indent=2) + "\n", encoding="utf-8"
    )
    (args.out / "calibration.md").write_text(calibrate.markdown(result), encoding="utf-8")
    state = "fitted" if result.fitted else f"not fitted: {result.reason}"
    print(f"forge: {result.rows} PRs, {result.positives} positive; {state}; "
          f"report at {args.out / 'calibration.md'}", file=sys.stderr)  # fmt: skip
    return 0
