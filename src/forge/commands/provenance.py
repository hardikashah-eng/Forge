"""``forge score --provenance``: who wrote the added lines. Shown, never scored."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from forge import provenance


def add_score_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provenance", action="store_true",
                        help="who wrote the added lines; shown, not scored")  # fmt: skip
    parser.add_argument("--agent-trace", type=Path, nargs="+",
                        help="Agent Trace record files or directories")  # fmt: skip


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """The Provenance section, when asked for."""
    if not (args.provenance or args.agent_trace):
        return ""
    sources = provenance.load_files(args.agent_trace or [])
    commits = provenance.commits(args.repo, card.base, card.head)
    provenance.load_notes(args.repo, commits, sources=sources)
    return provenance.markdown(provenance.attribute(args.repo, card.base, card.head, sources))
