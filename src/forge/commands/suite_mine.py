"""``forge suite-mine``: mine qualification cases from a repository's merged PRs."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from typing import Any

from forge import suite, suite_mine
from forge.testrun import Sandbox


def add_parsers(sub: Any) -> None:
    """Register ``forge suite-mine``."""
    help_text = "Mine improvement cases from merged PRs whose tests prove them"
    p = sub.add_parser("suite-mine", help=help_text)
    p.add_argument("repo", type=Path, help="a local clone with full history")
    p.add_argument("--name", required=True, help="suite name, e.g. flask")
    p.add_argument("--version", type=int, default=1)
    p.add_argument("--out", type=Path, default=Path("suites"))
    p.add_argument("--head", default="HEAD")
    p.add_argument("--test-command", default=suite_mine.DEFAULT_COMMAND,
                   help="test command; {tests} is replaced by the PR's test files")  # fmt: skip
    p.add_argument("--tests", nargs="*", help="globs for test files")
    p.add_argument("--reviewed", type=Path,
                   help="JSON lines of PR numbers with a human review comment")  # fmt: skip
    p.add_argument("--limit", type=int, default=20, help="cases to find")
    p.add_argument("--runs", type=int, default=2, help="runs per tree; differing runs = flaky")
    p.add_argument("--source", default="", help="repo URL for provenance links")
    p.add_argument("--sandbox-user", help="run the tests as this unprivileged user")
    p.add_argument("--timeout", type=int, default=600, help="seconds per test run")


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge suite-mine``; None for other commands."""
    if args.command != "suite-mine":
        return None
    try:
        reviewed = suite_mine.load_reviewed(args.reviewed) if args.reviewed else None
    except suite_mine.ReviewedFileError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="forge-mine-home-") as home:
        runner = suite_mine.sandbox_runner(Sandbox(args.sandbox_user, args.timeout), Path(home))
        result = suite_mine.mine(args.repo, args.head, command=args.test_command, runner=runner,
                                 test_globs=args.tests, reviewed=reviewed, limit=args.limit,
                                 runs=args.runs)  # fmt: skip
    for r in result.rejected:
        print(f"skip {r.sha[:12]} {r.pr}: {r.reason}", file=sys.stderr)
    try:
        directory = suite_mine.write(args.repo, args.head, result, args.out, args.name,
                                     args.version, args.test_command, args.source)  # fmt: skip
    except FileExistsError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    suite.load(directory)
    print(f"forge: {len(result.cases)} cases from {result.scanned} PRs scanned; "
          f"suite at {directory}", file=sys.stderr)  # fmt: skip
    return 0
