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
from forge.policy import ApprovalPolicy
from forge.policy import load as load_policy

EXIT_ON = {"block": {"block"}, "review": {"review", "block"}, "never": set()}

_ORDER = {"pass": 0, "review": 1, "block": 2}
_NO_RESULT = "> ⛔ **Agent registry:** the registry check produced no result.\n\n"


def _read_check(path: Path) -> dict[str, Any] | None:
    """The check result as a JSON object, or ``None`` when it is unreadable or not an object."""
    try:
        check = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return check if isinstance(check, dict) else None


def _budget(value: Any) -> int | None:
    """A risk budget as a whole number; ``None`` when it isn't one (``True`` is not 1)."""
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def agent_gate(
    path: Path | None, gate: str | None, required: bool = False, risk: int | None = None
) -> tuple[str | None, str]:
    """Raise the gate when the agent registry says the PR's author may not merge, or when
    the PR's Risk is over the agent's risk budget.

    With ``required`` (a registry is configured), a missing or unreadable check result
    blocks: the registry must be reached and verified, never skipped. A result that is
    malformed (not a JSON object, ``allowed`` not ``true``, an unknown gate level, a risk
    budget that is not a number) fails closed too, never open and never with a crash.
    """
    if gate is None:
        return gate, ""
    if path is None or not path.is_file():
        if required:
            return "block", ("> ⛔ **Agent registry:** a registry is configured, but its check "
                             "produced no result (unreachable or failed).\n\n")  # fmt: skip
        return gate, ""
    check = _read_check(path)
    if check is None:
        return "block", _NO_RESULT
    message = str(check.get("message", ""))
    if check.get("allowed") is not True:
        level = str(check.get("gate", "block"))
        level = level if level in _ORDER else "block"
        raised = level if _ORDER[level] > _ORDER[gate] else gate
        return raised, f"> ⛔ **Agent registry:** {message}\n\n"
    budget = check.get("risk_budget")
    limit = _budget(budget)
    if budget is not None and limit is None:
        return "block", (f"> ⛔ **Agent registry:** {message}, but its risk budget "
                         f"{budget!r} is not a number.\n\n")  # fmt: skip
    if limit is not None and risk is not None and risk > limit:
        return "block", (f"> ⛔ **Agent registry:** {message}, but this PR's Risk {risk} is over "
                         f"its risk budget of {budget}.\n\n")  # fmt: skip
    return gate, f"> ✅ **Agent registry:** {message}\n\n"


def approval_policy(path: Path | None) -> ApprovalPolicy:
    """The review-approval rules from a trusted checkout's .forge/policy.yaml."""
    if path is None or not path.is_file():
        return ApprovalPolicy()
    return load_policy(path.parent.parent).policy.gate.review_approval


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
    """The gate and the scorecard JSON; a missing or malformed card is no verdict.

    Malformed includes JSON that isn't an object (``[]``, a string, ``null``), dimensions
    that aren't a list of objects, and a Risk score that isn't a whole number: each would
    otherwise crash the post before any status is set.
    """
    if not path or not path.is_file():
        return None, {}
    try:
        card = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, {}
    if not _well_formed(card):
        return None, {}
    gate = str(card["gate"])
    return (gate if gate in ("pass", "review", "block") else None), card


def _well_formed(card: Any) -> bool:
    """A JSON object with a gate, a list of dimension objects, and a numeric (or no) Risk."""
    if not isinstance(card, dict) or "gate" not in card:
        return False
    dimensions = card.get("dimensions", [])
    if not isinstance(dimensions, list) or not all(isinstance(d, dict) for d in dimensions):
        return False
    risk = next((d.get("score") for d in dimensions if d.get("id") == "risk"), None)
    return risk is None or (isinstance(risk, int) and not isinstance(risk, bool))


def risk_of(card: dict[str, Any]) -> int | None:
    """The scorecard's Risk score, if it has one."""
    return next((d.get("score") for d in card.get("dimensions", []) if d.get("id") == "risk"),
                None)  # fmt: skip


def post(host: Host, args: argparse.Namespace) -> int:
    """Comment, then set the status; returns the exit code."""
    gate, card = read_card(args.scorecard)
    gate, note = agent_gate(args.agent_check, gate, args.registry_required, risk_of(card))
    if args.markdown and args.markdown.is_file() and gate is not None:
        try:
            url = host.comment(note + args.markdown.read_text(encoding="utf-8"))
            print(f"forge: scorecard posted to {url}", file=sys.stderr)
        except (URLError, OSError, ValueError) as exc:  # never fail the gate over a comment
            print(f"forge: could not comment on {host.name}: {exc}", file=sys.stderr)
    state, description = github.status_for(gate, EXIT_ON[args.fail_on])
    rules = approval_policy(args.policy)
    if gate == "review" and "review" not in EXIT_ON[args.fail_on] and rules.required:
        state, description = host.review_status(rules.min_approvals)
    host.set_status(state, description)
    print(f"forge: status {state} ({description}) on {args.sha[:12]}", file=sys.stderr)
    return 0 if state in ("success", "pending") else 1
