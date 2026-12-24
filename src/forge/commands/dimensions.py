"""``forge dimensions check``: validate custom dimension files before they're merged."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import custom_dimensions, scorecard


def add_parsers(sub: Any) -> None:
    p = sub.add_parser("dimensions", help="Custom dimensions in .forge/dimensions/")
    s = p.add_subparsers(dest="dimensions_command", required=True)
    check = s.add_parser("check", help="Validate every dimension file; list what each uses")
    check.add_argument("--repo", type=Path, default=Path("."))


def run(args: argparse.Namespace) -> int | None:
    if args.command != "dimensions":
        return None
    loaded, problems = custom_dimensions.load(args.repo)
    built_in = set(scorecard.available())
    problems += _duplicate_ids(loaded)
    for item in loaded:
        spec = item.spec
        missing = [s.collector for s in spec.scoring.signals
                   if s.collector not in custom_dimensions.COLLECTORS]  # fmt: skip
        if spec.id in built_in:
            problems.append(f"{item.path}: id {spec.id!r} is a built-in dimension")
        note = f"; collectors not built yet: {', '.join(sorted(set(missing)))}" if missing else ""
        print(f"{item.path}: {spec.id} v{spec.version} ({spec.status}), "
              f"{len(spec.scoring.signals)} signals, {spec.scoring.method}{note}")  # fmt: skip
    for problem in problems:
        print(f"forge: {problem}", file=sys.stderr)
    if not loaded and not problems:
        print(f"forge: no dimension files in {args.repo / custom_dimensions.DIRECTORY}")
    return 1 if problems else 0


def _duplicate_ids(loaded: list[custom_dimensions.Loaded]) -> list[str]:
    """One problem per id that more than one file defines. Results are keyed by id, so two
    files with one id would both be scored under it and lookups would see only the first."""
    paths: dict[str, list[str]] = {}
    for item in loaded:
        paths.setdefault(item.spec.id, []).append(item.path)
    return [f"{', '.join(files)}: id {dimension_id!r} is defined by {len(files)} files"
            for dimension_id, files in sorted(paths.items()) if len(files) > 1]  # fmt: skip
