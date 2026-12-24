"""``forge mutate`` and ``forge score --mutation-evidence``: do the tests catch changes to
the PR's own lines? Shown on the scorecard, never scored or gated. See
docs/mutation-testing.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import covmap, mutation, outfile
from forge.context import open_context
from forge.gitutil import GitError
from forge.tests_network import add_network_options, network_policy


def add_parsers(sub: Any) -> None:
    """Register ``forge mutate``."""
    p = sub.add_parser(
        "mutate",
        help="Mutation testing on the changed lines: which small breaks do the tests catch?",
        description="Runs code from the PR once per mutant. Use it in a sandbox job with no "
        "secrets, ideally with --sandbox-user. The result is evidence, never a gate.",
    )
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--policy-ref", help="trusted revision for .forge/ (default: --base)")
    p.add_argument("--out", type=Path, required=True, help="where to write the evidence")
    p.add_argument("--allow-exec", action="store_true", help="required: tests run PR code")
    p.add_argument("--sandbox-user", help="run everything as this unprivileged user")
    p.add_argument("--timeout", type=int, default=1800,
                   help="seconds for setup and the unmutated test run")  # fmt: skip
    p.add_argument("--mutant-timeout", type=int,
                   help="seconds per mutant (default: 4x the clean run, at least 30)")  # fmt: skip
    defaults = mutation.Budget()
    p.add_argument("--max-mutants", type=int, default=defaults.max_mutants,
                   help="more mutants than this: n/a, nothing runs")  # fmt: skip
    p.add_argument("--per-line", type=int, default=defaults.per_line,
                   help="mutants per changed line, by operator priority")  # fmt: skip
    p.add_argument("--max-seconds", type=int, default=defaults.max_seconds,
                   help="wall-clock safety cap; tripping it makes the score n/a")  # fmt: skip
    p.add_argument("--test-selection", choices=["coverage", "full"], default="coverage",
                   help="coverage (default): run each mutant against only the tests that "
                   "execute its line, from a per-test coverage map; full: the whole suite. "
                   "The verdicts are the same")  # fmt: skip
    p.add_argument("--coverage-map", type=Path,
                   help="JSON from `forge coverage-map` for this head (default: collected "
                   "during the unmutated run)")  # fmt: skip
    add_network_options(p)  # the same sandbox as `forge tests run`: no network for tests


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge mutate``; None for other commands. Always exits 0 on a result."""
    if args.command != "mutate":
        return None
    if not args.allow_exec:
        print("forge: mutation testing runs the PR's code; pass --allow-exec (in a sandbox job)",
              file=sys.stderr)  # fmt: skip
        return 2
    if min(args.max_mutants, args.per_line, args.max_seconds) < 1:
        print("forge: --max-mutants, --per-line and --max-seconds must be at least 1",
              file=sys.stderr)  # fmt: skip
        return 2
    if args.timeout < 1 or (args.mutant_timeout is not None and args.mutant_timeout < 1):
        # A timeout below 1 s times every run out at once; a mutant that times out counts
        # as caught, so --mutant-timeout -1 would score 100% with no test run.
        print("forge: --timeout and --mutant-timeout must be at least 1 second",
              file=sys.stderr)  # fmt: skip
        return 2
    budget = mutation.Budget(max_mutants=args.max_mutants, per_line=args.per_line,
                             max_seconds=args.max_seconds)  # fmt: skip
    try:
        given = covmap.load(args.coverage_map) if args.coverage_map else None
    except (OSError, ValueError) as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if problem := outfile.check(args.out):
        print(f"forge: --out {problem}", file=sys.stderr)
        return 2
    try:
        with open_context(args.repo, args.base, args.head, args.policy_ref) as ctx:
            evidence = mutation.collect(ctx, sandbox_user=args.sandbox_user,
                                        timeout=args.timeout, budget=budget,
                                        mutant_timeout=args.mutant_timeout,
                                        selection=args.test_selection,
                                        coverage_map=given,
                                        network=network_policy(args))  # fmt: skip
    except GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if problem := outfile.write(args.out, evidence.model_dump_json(indent=2)):
        print(f"forge: --out {problem}", file=sys.stderr)
        return 2
    print(f"forge: mutation testing: {mutation.summary(evidence)}", file=sys.stderr)
    return 0


def add_score_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--mutation-evidence", type=Path,
                        help="JSON from `forge mutate`; shown, never scored")  # fmt: skip


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """The mutation section, when evidence was given. Never part of the score."""
    path = getattr(args, "mutation_evidence", None)
    if path is None:
        return ""
    try:
        evidence = mutation.load(path)
    except (OSError, ValueError) as exc:
        return f"\n### Mutation testing on changed lines (informational)\n\nNot shown: {exc}\n"
    return mutation.markdown(evidence, head=card.head)
