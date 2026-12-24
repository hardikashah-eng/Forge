"""``forge detect-drift``: propose risk-profile updates from new hot spots and reverts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import drift, gitutil, profiling
from forge.commands.profile import history_options

OUT = Path(".forge/risk-profile.drift.yaml")


def add_parsers(sub: Any) -> None:
    """Register ``forge detect-drift``."""
    help_text = "Compare the reviewed risk profile with the history since it"
    p = sub.add_parser("detect-drift", help=help_text)
    history_options(p)
    p.add_argument("--threshold", type=float, default=0.2,
                   help="score difference that counts as drift")  # fmt: skip
    p.add_argument("--since", type=int, default=None,
                   help="epoch seconds; default: when the profile last changed")  # fmt: skip
    p.add_argument("--out", type=Path, default=OUT, help="proposal file ('-' for stdout)")
    p.add_argument("--fail-on-drift", action="store_true",
                   help="exit 1 when something should be raised (for a scheduled job)")  # fmt: skip


def _write(args: argparse.Namespace, result: drift.Drift) -> int:
    if str(args.out) == "-":
        print(profiling.to_yaml(result.profile, drift.HEAD), end="")
        return 0
    out = args.out if args.out.is_absolute() else args.repo / args.out
    if out.resolve() == (args.repo / drift.LIVE).resolve():
        print("forge: won't write the live profile; a person saves it after review",
              file=sys.stderr)  # fmt: skip
        return 2
    try:  # a bad --out: one line and exit 2, not a traceback that reads as "drift" (exit 1)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(profiling.to_yaml(result.profile, drift.HEAD), encoding="utf-8")
    except OSError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    print(f"forge: proposal written to {out}; review it before saving it as {drift.LIVE}",
          file=sys.stderr)  # fmt: skip
    return 0


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge detect-drift``; None for other commands."""
    if args.command != "detect-drift":
        return None
    try:  # else a typo'd --rev reads as "no reviewed profile" and sends people to draft one
        commit = gitutil.resolve(args.repo, args.rev)  # an annotated tag: its commit
    except gitutil.GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    result = drift.detect(args.repo, commit, args.window_days, args.depth, args.threshold,
                          args.since)  # fmt: skip
    if result is None:
        print(f"forge: no reviewed {drift.LIVE} at {args.rev}; run `forge propose-profile`",
              file=sys.stderr)  # fmt: skip
        return 2
    print(drift.markdown(result), end="", file=sys.stdout if str(args.out) != "-" else sys.stderr)
    raised = any(f.proposed is not None for f in result.findings)
    if raised or str(args.out) == "-":
        code = _write(args, result)
        if code:
            return code
    return 1 if raised and args.fail_on_drift else 0
