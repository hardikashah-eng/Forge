"""``forge coverage-map``: which lines of the PR's code each test executes (FRG-06a).

Evidence for the fluff measure and for ``forge mutate``'s test selection; never scored
or gated. See docs/coverage-map.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import covmap, outfile
from forge.context import open_context
from forge.gitutil import GitError
from forge.tests_network import add_network_options, network_policy


def add_parsers(sub: Any) -> None:
    """Register ``forge coverage-map``."""
    p = sub.add_parser(
        "coverage-map",
        help="Per-test coverage: which lines of the repo each test executes (Python)",
        description="Runs the PR's tests once, the way `forge tests run` does, with a pytest "
        "plugin that records the lines each test executes. Runs PR code: use it in a sandbox "
        "job with no secrets, ideally with --sandbox-user. Evidence, never a gate.",
    )
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--policy-ref", help="trusted revision for .forge/ (default: --base)")
    p.add_argument("--out", type=Path, required=True, help="where to write the map")
    p.add_argument("--allow-exec", action="store_true", help="required: tests run PR code")
    p.add_argument("--sandbox-user", help="run everything as this unprivileged user")
    p.add_argument("--timeout", type=int, default=1800, help="seconds for setup and each run")
    p.add_argument("--overhead", action="store_true",
                   help="also time one run without the plugin")  # fmt: skip
    add_network_options(p)  # the same sandbox as `forge tests run`: no network for tests


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge coverage-map``; None for other commands. Exits 0 on a result."""
    if args.command != "coverage-map":
        return None
    if args.timeout < 1:  # below 1 s every run times out at once: "setup failed (124)"
        print("forge: --timeout must be at least 1 second", file=sys.stderr)
        return 2
    if not args.allow_exec:
        print("forge: the coverage map runs the PR's tests; pass --allow-exec (in a sandbox job)",
              file=sys.stderr)  # fmt: skip
        return 2
    if problem := outfile.check(args.out):
        print(f"forge: --out {problem}", file=sys.stderr)
        return 2
    try:
        with open_context(args.repo, args.base, args.head, args.policy_ref) as ctx:
            if "python" not in ctx.standards:
                print("forge: no Python standards for this repo", file=sys.stderr)
                return 2
            cmap = covmap.collect(ctx, sandbox_user=args.sandbox_user, timeout=args.timeout,
                                  overhead=args.overhead, network=network_policy(args))  # fmt: skip
    except GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if problem := outfile.write(args.out, cmap.model_dump_json(indent=2)):
        print(f"forge: --out {problem}", file=sys.stderr)
        return 2
    print(f"forge: coverage map: {covmap.summary(cmap)}", file=sys.stderr)
    return 0
