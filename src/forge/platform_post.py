"""Post a verdict on a code host other than GitHub: the same steps, a different API.

``forge post`` (GitHub) and ``forge post-bitbucket`` / ``forge post-gitlab`` share the
verdict: the scorecard's gate, raised by the agent-registry check, mapped to a status, and
REVIEW held until people approve. Each host supplies only how to comment, how to set the
status and how to count approvals.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import URLError

from forge import github


@dataclass
class Host:
    """What one code host does for the gate. ``state`` uses GitHub-style names."""

    name: str
    comment: Callable[[str], str]  # Markdown -> comment URL
    set_status: Callable[[str, str], None]  # (state, description)
    review_status: Callable[[int], tuple[str, str]]  # min approvals -> (state, description)


def add_common_options(p: argparse.ArgumentParser) -> None:
    """The options every ``forge post-<host>`` command takes."""
    p.add_argument("--sha", required=True, help="head commit to set the status on")
    p.add_argument("--scorecard", type=Path, help="JSON from `forge score --json`")
    p.add_argument("--markdown", type=Path, help="Markdown from `forge score`")
    p.add_argument("--target-url", help="link shown on the status, e.g. the pipeline")
    p.add_argument("--fail-on", choices=["block", "review", "never"], default="block")
    p.add_argument("--policy", type=Path, help="trusted .forge/policy.yaml")
    p.add_argument("--registry-required", action="store_true")
    p.add_argument("--agent-check", type=Path, help="JSON from `forge agent check --json`")


def read_card(path: Path | None) -> tuple[str | None, dict[str, Any]]:
    """The gate and the scorecard JSON; a missing or malformed card is no verdict."""
    if not path or not path.is_file():
        return None, {}
    try:
        card = json.loads(path.read_text(encoding="utf-8"))
        gate = str(card["gate"])
    except (ValueError, KeyError):
        return None, {}
    return (gate if gate in ("pass", "review", "block") else None), card


def risk_of(card: dict[str, Any]) -> int | None:
    """The scorecard's Risk score, if it has one."""
    return next((d.get("score") for d in card.get("dimensions", []) if d.get("id") == "risk"),
                None)  # fmt: skip


def post(host: Host, args: argparse.Namespace) -> int:
    """Comment, then set the status; returns the exit code."""
    from forge.cli import _EXIT_ON, _agent_gate, _approval_policy

    gate, card = read_card(args.scorecard)
    gate, note = _agent_gate(args.agent_check, gate, args.registry_required, risk_of(card))
    if args.markdown and args.markdown.is_file() and gate is not None:
        try:
            url = host.comment(note + args.markdown.read_text(encoding="utf-8"))
            print(f"forge: scorecard posted to {url}", file=sys.stderr)
        except (URLError, OSError, ValueError) as exc:  # never fail the gate over a comment
            print(f"forge: could not comment on {host.name}: {exc}", file=sys.stderr)
    state, description = github.status_for(gate, _EXIT_ON[args.fail_on])
    rules = _approval_policy(args.policy)
    if gate == "review" and "review" not in _EXIT_ON[args.fail_on] and rules.required:
        state, description = host.review_status(rules.min_approvals)
    host.set_status(state, description)
    print(f"forge: status {state} ({description}) on {args.sha[:12]}", file=sys.stderr)
    return 0 if state in ("success", "pending") else 1
