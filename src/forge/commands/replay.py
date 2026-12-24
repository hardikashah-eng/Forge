"""``forge replay``: the proof replay (case-control, resumable, parallel backtest)."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from forge import backtest, replay, review_history
from forge.commands.ci_history import add_review_option
from forge.commands.validate import _checkout


def add_parsers(sub: Any) -> None:
    """Register ``forge replay``."""
    p = sub.add_parser("replay", help="Backtest every labelled PR plus a weighted sample, "
                                      "resumable and in parallel")  # fmt: skip
    p.add_argument("repo", help="a local clone (full history) or a git URL")
    p.add_argument("--controls-per-positive", type=int, default=10, metavar="N",
                   help="clean PRs sampled per L1/L2 PR (0: score the newest --count)")  # fmt: skip
    p.add_argument("--count", type=int, default=200, help="with N = 0: newest PRs to score")
    p.add_argument("--seed", type=int, default=20261219, help="sample seed (recorded)")
    p.add_argument("--jobs", type=int, default=1, help="PRs scored in parallel")
    p.add_argument("--runs", type=int, default=2, help="times to score each PR (must match)")
    p.add_argument("--only", nargs="*", help="score only these dimensions")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--window-days", type=int, default=180)
    p.add_argument("--include-censored", action="store_true")
    p.add_argument("--no-szz", action="store_true", help="label without SZZ (faster)")
    p.add_argument("--name", help="repo name recorded on each row (default: from the argument)")
    p.add_argument("--shard", type=parse_shard, default="0/1", metavar="I/N",
                   help="every N-th PR of the plan from I, counting from 0: 0/3, 1/3, 2/3 "
                   "(CI matrices)")  # fmt: skip
    p.add_argument("--out", type=Path, default=Path("replay"),
                   help="output directory; rerunning the same plan resumes")  # fmt: skip
    add_review_option(p)


def parse_shard(text: str) -> tuple[int, int]:
    """``--shard I/N`` as ``(I, N)``. Shards count from 0, so ``0 <= I < N``; anything else
    is refused before the clone and the plan, because a shard outside the range would score
    no PRs and still exit 0, and N = 0 would crash after the plan was built."""
    index, slash, count = text.partition("/")
    try:
        i, n = int(index), int(count)
    except ValueError:
        i = n = -1
    if not slash or n < 1 or not 0 <= i < n:
        raise argparse.ArgumentTypeError(
            f"{text!r}: expected I/N with 0 <= I < N (shards count from 0, e.g. 0/3 to 2/3)"
        )
    return i, n


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge replay``; None for other commands."""
    if args.command != "replay":
        return None
    name = args.name or repo_name(args.repo)
    per = args.controls_per_positive or None
    with tempfile.TemporaryDirectory(prefix="forge-replay-") as tmp:
        repo = _checkout(args.repo, Path(tmp))
        try:
            p = replay.plan(repo, name, args.head, args.count, args.window_days,
                            args.include_censored, per, args.seed, szz=not args.no_szz,
                            reviews=review_history.load_optional(args.review_history))  # fmt: skip
            rows = replay.run(repo, p, args.out, args.runs, args.only, args.jobs,
                              progress=lambda line: print(line, file=sys.stderr),
                              shard=args.shard)  # fmt: skip
        except backtest.ReproducibilityError as err:
            print(f"forge: not reproducible, stopping: {err}", file=sys.stderr)
            return 1
        except replay.PlanMismatch as err:
            print(f"forge: {err}", file=sys.stderr)
            return 2
        except review_history.ReviewHistoryError as err:
            print(f"forge: {err}", file=sys.stderr)
            return 2
    m = backtest.metrics(rows)
    path = backtest.write(rows, m, args.out, name)
    print(f"forge: {m.prs} PRs standing for {m.population:g}, {m.positives} positives, catch "
          f"rate {backtest._pct(m.catch_rate)} at review load {backtest._pct(m.review_load)}; "
          f"report at {path}")  # fmt: skip
    return 0


def repo_name(repo: str) -> str:
    """The name ``forge replay`` records when there's no ``--name``: a local clone's own
    directory name (so ``.``, ``..`` and ``<clone>/.git`` name the clone, not the path), else
    the URL's last path part; either without a ``.git`` suffix."""
    if Path(repo).is_dir():
        path = Path(os.path.abspath(repo))  # not resolve(): a symlinked clone keeps its name
        if path.name == ".git":
            path = path.parent
        return path.name.removesuffix(".git") or str(path)
    return repo.rstrip("/").removesuffix(".git").split("/")[-1]
