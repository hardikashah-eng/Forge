"""``forge tests run --timeout``: refuse a timeout below one second before anything runs.

``forge tests run`` lives in ``forge/cli.py``, which contributions don't edit. Command
modules run before ``cli.py``'s own commands, so this module sees ``forge tests run``
first and answers only when ``--timeout`` is below 1; otherwise it returns None and the
command runs as before. Below a second every setup and test command times out at once,
and the evidence said "setup failed (124)" for both trees with exit 0.
"""

from __future__ import annotations

import argparse
import sys


def run(args: argparse.Namespace) -> int | None:
    """Exit 2 for ``forge tests run --timeout`` below 1; None for everything else."""
    if args.command != "tests" or getattr(args, "tests_command", None) != "run":
        return None
    if args.timeout < 1:  # below 1 s every command times out at once: "setup failed (124)"
        print("forge: --timeout must be at least 1 second", file=sys.stderr)
        return 2
    return None
