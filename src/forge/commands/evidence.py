"""``forge score --sarif`` and ``--advisory``: evidence from other tools.

Trusted SARIF feeds the Security dimension (scored, in the fingerprint); advisory SARIF
is shown on the scorecard and never scored. See docs/evidence.md.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from forge import report


def add_score_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--sarif", type=Path, nargs="+",
                        help="trusted scanner reports for the Security dimension")  # fmt: skip
    parser.add_argument("--advisory", type=Path, nargs="+",
                        help="SARIF shown on the scorecard, never scored")  # fmt: skip


def before_score(args: argparse.Namespace) -> None:
    if args.sarif:
        os.environ["FORGE_SARIF"] = os.pathsep.join(str(p) for p in args.sarif)


def score_extras(args: argparse.Namespace, card: Any) -> str:
    return report.advisory_markdown(args.advisory) if args.advisory else ""
