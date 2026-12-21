"""``forge packs``: list the shipped policy packs, or show one pack's rules and coverage."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from forge import packreport, packs


def add_parsers(sub: Any) -> None:
    """Register ``forge packs``."""
    p = sub.add_parser("packs", help="List policy packs (MISRA C++, ISO 26262) or show one")
    p.add_argument("name", nargs="?", help="pack to show; omit to list every pack")
    p.add_argument("--repo", type=Path, default=None,
                   help="show the pack as this repo's .forge/standards uses it")  # fmt: skip
    p.add_argument("--json", action="store_true", help="print JSON instead of Markdown")


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge packs``; None for other commands."""
    if args.command != "packs":
        return None
    names = [args.name] if args.name else packs.available()
    try:
        views = [packreport.view(n, args.repo) for n in names]
    except packs.PackError as err:
        print(f"forge: {err}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([v.model_dump(mode="json") for v in views], indent=2))
    else:
        print("\n".join(packreport.markdown(v) for v in views), end="")
    return 0
