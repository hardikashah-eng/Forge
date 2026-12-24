"""``forge scanner-coverage`` and ``forge score --scanner-coverage``: the languages and file
kinds a PR changes that no security scanner covers. Shown, never scored or gated. See
docs/scanner-coverage.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from forge import scanner_coverage
from forge.gitutil import GitError

_COVERS_HELP = "a SARIF tool Forge doesn't know and the file kinds it scans, e.g. MyScan=go,rust"


def add_parsers(sub: Any) -> None:
    """Register ``forge scanner-coverage``."""
    p = sub.add_parser(
        "scanner-coverage",
        help="Which languages and file kinds in a PR no security scanner covers",
        description="Reads the trusted SARIF reports and the CI files at the trusted "
        "revision. Informational: always exits 0 on a result, never gates.",
    )
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--policy-ref", help="trusted revision for CI files (default: --base)")
    p.add_argument("--no-merge-base", action="store_true")
    p.add_argument("--sarif", type=Path, nargs="*", default=[],
                   help="trusted scanner reports, as given to forge score --sarif")  # fmt: skip
    p.add_argument("--scanner-covers", action="append", default=[], metavar="NAME=AREAS",
                   help=_COVERS_HELP)  # fmt: skip
    p.add_argument("--json", action="store_true", help="print the result as JSON")


def _collect(args: argparse.Namespace, reports: list[Path]) -> scanner_coverage.Coverage:
    extra = scanner_coverage.parse_extra(list(getattr(args, "scanner_covers", None) or []))
    return scanner_coverage.collect(
        args.repo, args.base, args.head, reports, policy_ref=args.policy_ref,
        use_merge_base=not args.no_merge_base, extra=extra,
    )  # fmt: skip


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge scanner-coverage``; None for other commands."""
    if args.command != "scanner-coverage":
        return None
    try:
        cov = _collect(args, list(args.sarif))
    except (GitError, OSError, ValueError) as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({**cov.model_dump(), "gaps": cov.gaps}, indent=2))
    else:
        print(scanner_coverage.markdown(cov), end="")
    return 0


def add_score_options(parser: argparse.ArgumentParser) -> None:
    """Add ``--scanner-coverage`` and ``--scanner-covers`` to ``forge score``."""
    parser.add_argument("--scanner-coverage", action="store_true",
                        help="show file kinds no scanner covers; never scored")  # fmt: skip
    parser.add_argument("--scanner-covers", action="append", default=[], metavar="NAME=AREAS",
                        help=_COVERS_HELP)  # fmt: skip


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """The coverage section, when asked for. Never part of the score or the fingerprint."""
    if not getattr(args, "scanner_coverage", False):
        return ""
    try:
        cov = _collect(args, list(getattr(args, "sarif", None) or []))
    except (GitError, OSError, ValueError) as exc:
        return f"\n### Scanner coverage (informational)\n\nNot shown: {exc}\n"
    return scanner_coverage.markdown(cov)
