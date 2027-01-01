"""``forge init``: one pinned workflow and a starter policy, nothing to copy or maintain."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import init


def add_parsers(sub: Any) -> None:
    """Register ``forge init``."""
    p = sub.add_parser("init", help="Set up Forge Lite: one pinned workflow and a policy")
    p.add_argument("--repo", type=Path, default=Path("."), help="repository root to write into")
    p.add_argument("--forge-ref", help="Forge commit to pin (default: the tip of Forge's main)")
    p.add_argument("--enforce", action="store_true",
                   help="fail the check at BLOCK from day one (default: shadow mode)")  # fmt: skip
    p.add_argument("--force", action="store_true", help="overwrite existing files")


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge init``; None for other commands."""
    if args.command != "init":
        return None
    try:
        ref = args.forge_ref or init.latest_ref()
        written = init.write(args.repo, ref, args.enforce, args.force)
    except init.InitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    for path in written:
        print(f"forge: wrote {path}", file=sys.stderr)
    mode = "enforce" if args.enforce else "shadow"
    print(f"forge: Forge Lite pinned to {ref[:12]} in {mode} mode. Commit both files in a pull "
          "request; its own run posts the first scorecard. Next: docs/lite.md",
          file=sys.stderr)  # fmt: skip
    return 0
