"""``forge safety-evidence``: which qualification record fields answer ISO 26262-8 and ASPICE."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from forge import safety_evidence


def add_parsers(sub: Any) -> None:
    """Register ``forge safety-evidence``."""
    p = sub.add_parser(
        "safety-evidence",
        help="Map qualification records to ISO 26262-8 clause 11 and ASPICE evidence",
    )
    p.add_argument(
        "--report",
        type=Path,
        default=None,
        help="a sealed qualification report: show which mapped fields it holds",
    )
    p.add_argument("--format", choices=("md", "json"), default="md")


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge safety-evidence``; None for other commands. Reads only."""
    if args.command != "safety-evidence":
        return None
    covered = None
    if args.report is not None:
        try:
            covered = safety_evidence.coverage(args.report)
        except (OSError, ValueError, ValidationError) as exc:
            print(f"forge: {exc}", file=sys.stderr)
            return 2
    if args.format == "json":
        out = safety_evidence.mapping()
        if covered is not None:
            out["coverage"] = covered
        print(json.dumps(out, indent=2))
    else:
        print(safety_evidence.markdown(covered), end="")
    return 0
