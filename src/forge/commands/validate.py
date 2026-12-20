"""``forge outcomes`` and ``forge backtest``: label merged PRs, then replay them."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from forge import backtest, outcomes, replay


def add_parsers(sub: Any) -> None:
    out = sub.add_parser(
        "outcomes", help="Label each merged PR as reverted, regression-linked or SZZ-traced"
    )
    out.add_argument("repo", help="a local clone (full history) or a git URL")
    out.add_argument("--head", default="HEAD")
    out.add_argument("--window-days", type=int, default=180)
    out.add_argument("--no-szz", action="store_true", help="skip blame-based SZZ (faster)")
    out.add_argument("--positives", action="store_true", help="only print labelled PRs")

    bt = sub.add_parser(
        "backtest", help="Score merged PRs as the gate would have, against what happened after"
    )
    bt.add_argument("repo", help="a local clone (full history) or a git URL")
    bt.add_argument("--count", type=int, default=200, help="merged code PRs to score")
    bt.add_argument("--head", default="HEAD")
    bt.add_argument("--runs", type=int, default=2, help="times to score each PR (must match)")
    bt.add_argument("--only", nargs="*", help="score only these dimensions")
    bt.add_argument("--window-days", type=int, default=180)
    bt.add_argument("--include-censored", action="store_true",
                    help="include PRs too recent for their outcome to be known")  # fmt: skip
    bt.add_argument("--out", type=Path, default=Path("backtest"),
                    help="output directory; a rerun with the same plan resumes")  # fmt: skip
    bt.add_argument("--controls-per-positive", type=int, default=None, metavar="N",
                    help="case-control: all L1/L2 PRs plus N clean PRs each")  # fmt: skip
    bt.add_argument("--seed", type=int, default=20261219, help="case-control sample seed")
    bt.add_argument("--jobs", type=int, default=1, help="PRs scored in parallel")
    bt.add_argument("--no-szz", action="store_true", help="label without SZZ (faster)")
    bt.add_argument("--name", help="repo name recorded on each row (default: the argument)")


def _checkout(repo: str, work: Path) -> Path:
    if Path(repo).is_dir():
        return Path(repo)
    dest = work / "repo"
    subprocess.run(["git", "clone", "--quiet", repo, str(dest)], check=True, capture_output=True)
    return dest


def run(args: argparse.Namespace) -> int | None:
    if args.command not in ("outcomes", "backtest"):
        return None
    with tempfile.TemporaryDirectory(prefix="forge-validate-") as tmp:
        repo = _checkout(args.repo, Path(tmp))
        if args.command == "outcomes":
            ledger = outcomes.label(repo, args.head, args.window_days, szz=not args.no_szz)
            for outcome in ledger:
                if args.positives and not outcome.labels:
                    continue
                print(json.dumps(outcome.model_dump(mode="json"), sort_keys=True))
            return 0
        name = args.name or args.repo.rstrip("/").removesuffix(".git").split("/")[-1]
        try:
            p = replay.plan(repo, name, args.head, args.count, args.window_days,
                            args.include_censored, args.controls_per_positive, args.seed,
                            szz=not args.no_szz)  # fmt: skip
            rows = replay.run(repo, p, args.out, args.runs, args.only, args.jobs,
                              progress=lambda line: print(line, file=sys.stderr))  # fmt: skip
        except backtest.ReproducibilityError as err:
            print(f"forge: not reproducible, stopping: {err}", file=sys.stderr)
            return 1
        except replay.PlanMismatch as err:
            print(f"forge: {err}", file=sys.stderr)
            return 2
        m = backtest.metrics(rows)
        path = backtest.write(rows, m, args.out, args.repo)
        print(f"forge: {m.prs} PRs, {m.positives} positives, catch rate "
              f"{backtest._pct(m.catch_rate)} at review load {backtest._pct(m.review_load)}; "
              f"report at {path}")  # fmt: skip
        return 0
