"""``forge outcomes`` and ``forge backtest``: label merged PRs, then replay them."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from forge import backtest, ci_history, outcomes, review_history
from forge.commands.ci_history import add_outcome_options


def add_parsers(sub: Any) -> None:
    out = sub.add_parser(
        "outcomes",
        help="Label each merged PR: reverted, regression, SZZ, broke main, fixed forward",
    )
    out.add_argument("repo", help="a local clone (full history) or a git URL")
    out.add_argument("--head", default="HEAD")
    out.add_argument("--window-days", type=int, default=180)
    out.add_argument("--no-szz", action="store_true", help="skip blame-based SZZ (faster)")
    out.add_argument("--positives", action="store_true", help="only print labelled PRs")
    add_outcome_options(out)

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
    bt.add_argument("--out", type=Path, default=Path("backtest"), help="output directory")


def _checkout(repo: str, work: Path) -> Path:
    """``repo`` itself if it's a directory, else a clone of it in ``work``.

    A path that doesn't exist, or a URL that won't clone, prints why and exits 2 (input error)
    instead of a ``git clone`` traceback; ``forge replay`` shares this.
    """
    if Path(repo).is_dir():
        return Path(repo)
    # git's own rule: "scheme://…" or scp-like "[user@]host:path" (no slash before the colon)
    # is a URL; anything else is a local path, and a local path that isn't there is a typo.
    head, colon, _ = repo.partition(":")
    if "://" not in repo and not (colon and "/" not in head) and not Path(repo).exists():
        print(f"forge: no such directory: {repo} (give a local clone or a git URL)",
              file=sys.stderr)  # fmt: skip
        raise SystemExit(2)
    dest = work / "repo"
    try:
        subprocess.run(["git", "clone", "--quiet", repo, str(dest)], check=True,
                       capture_output=True, text=True)  # fmt: skip
    except subprocess.CalledProcessError as err:
        # git's first "fatal:" line says why; the lines after it are generic advice.
        fatal = [ln for ln in (err.stderr or "").splitlines() if ln.startswith("fatal: ")]
        why = fatal[0].removeprefix("fatal: ") if fatal else f"git clone exited {err.returncode}"
        print(f"forge: could not clone {repo}: {why}", file=sys.stderr)
        raise SystemExit(2) from None
    return dest


def run(args: argparse.Namespace) -> int | None:
    if args.command not in ("outcomes", "backtest"):
        return None
    with tempfile.TemporaryDirectory(prefix="forge-validate-") as tmp:
        repo = _checkout(args.repo, Path(tmp))
        if args.command == "outcomes":
            ci = ci_history.load(args.ci_history) if args.ci_history else None
            try:
                reviews = review_history.load_optional(args.review_history)
            except review_history.ReviewHistoryError as err:
                print(f"forge: {err}", file=sys.stderr)
                return 2
            ledger = outcomes.label(repo, args.head, args.window_days, szz=not args.no_szz,
                                    fixed_forward_days=args.fixed_forward_days, ci=ci,
                                    reviews=reviews)  # fmt: skip
            for outcome in ledger:
                if args.positives and not outcome.labels:
                    continue
                print(json.dumps(outcome.model_dump(mode="json"), sort_keys=True))
            return 0
        try:
            rows, m = backtest.run(
                repo, args.count, args.head, args.runs, args.only, args.include_censored,
                args.window_days, progress=lambda line: print(line, file=sys.stderr),
            )  # fmt: skip
        except backtest.ReproducibilityError as err:
            print(f"forge: not reproducible, stopping: {err}", file=sys.stderr)
            return 1
        path = backtest.write(rows, m, args.out, args.repo)
        print(f"forge: {m.prs} PRs, {m.positives} positives, catch rate "
              f"{backtest._pct(m.catch_rate)} at review load {backtest._pct(m.review_load)}; "
              f"report at {path}")  # fmt: skip
        return 0
