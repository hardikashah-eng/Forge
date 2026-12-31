"""``forge score --lite``: the zero-config check, Compliance (with test integrity) and Scope.

Lite needs nothing set up first: no reviewed risk profile (Risk isn't scored), no sandbox user
and no trusted test run (tests aren't executed; test integrity is read from the diff), no
scanner reports. It still reads ``.forge/policy.yaml`` from the trusted revision if one exists.
It is the check for a team's first day, not the trusted gate: see docs/lite.md.
"""

from __future__ import annotations

import argparse
import sys

LITE_DIMENSIONS = ["compliance", "scope"]
# Options that need the full gate's set-up; with --lite they would be ignored, so refuse.
_FULL_ONLY = ("only", "allow_exec", "test_evidence", "sarif")


def add_score_options(parser: argparse.ArgumentParser) -> None:
    """Add ``--lite`` to ``forge score``."""
    parser.add_argument("--lite", action="store_true",
                        help="zero-config: Compliance (with test integrity) and Scope only; "
                             "no risk profile, sandbox or test run needed")  # fmt: skip


def conflicts(args: argparse.Namespace) -> list[str]:
    """The full-gate options given together with ``--lite``."""
    return [f"--{name.replace('_', '-')}" for name in _FULL_ONLY if getattr(args, name, None)]


def before_score(args: argparse.Namespace) -> None:
    """Narrow ``forge score`` to the Lite dimensions."""
    if getattr(args, "command", None) != "score" or not getattr(args, "lite", False):
        return
    clash = conflicts(args)
    if clash:
        print(f"forge: --lite can't be combined with {', '.join(clash)}; drop --lite to use "
              "the full gate", file=sys.stderr)  # fmt: skip
        raise SystemExit(2)
    args.only = list(LITE_DIMENSIONS)
