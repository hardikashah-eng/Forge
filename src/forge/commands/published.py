"""``forge bench-published``: score agents' published benchmark patches as pull requests."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from forge import published


def add_parsers(sub: Any) -> None:
    """Register ``forge bench-published``."""
    help_text = "Score published agent patches (SWE-bench style) as pull requests"
    p = sub.add_parser("bench-published", help=help_text)
    p.add_argument("--tasks", type=Path, required=True,
                   help="JSON: instance_id -> {repo, base, reference?}")  # fmt: skip
    p.add_argument("--predictions", type=Path, required=True,
                   help="folder of <agent>.jsonl (all_preds), <agent>.resolved.json")  # fmt: skip
    p.add_argument("--out", type=Path, default=Path("published/rows.jsonl"),
                   help="JSON lines; a rerun skips pairs already here")  # fmt: skip
    p.add_argument("--jobs", type=int, default=1)
    p.add_argument("--report", type=Path, help="also write the Markdown summary here")


Inputs = tuple[dict[str, published.Task], dict[str, dict[str, str]], dict[str, set[str]]]


def _inputs(args: argparse.Namespace) -> Inputs:
    raw = json.loads(args.tasks.read_text(encoding="utf-8"))
    tasks = {i: published.Task(instance_id=i, **t) for i, t in raw.items()}
    preds: dict[str, dict[str, str]] = {}
    resolved: dict[str, set[str]] = {}
    for path in sorted(args.predictions.glob("*.jsonl")):
        preds[path.stem] = published.load_predictions(path)
        marks = path.with_suffix(".resolved.json")
        if marks.is_file():
            resolved[path.stem] = published.load_resolved(marks)
    return tasks, preds, resolved


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge bench-published``; None for other commands."""
    if args.command != "bench-published":
        return None
    try:
        tasks, preds, resolved = _inputs(args)
    except (OSError, ValueError, TypeError) as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if not preds:
        print(f"forge: no <agent>.jsonl in {args.predictions}", file=sys.stderr)
        return 2
    rows = published.score_all(tasks, preds, resolved, args.out, args.jobs,
                               progress=lambda line: print(line, file=sys.stderr))  # fmt: skip
    text = published.markdown(rows)
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0
