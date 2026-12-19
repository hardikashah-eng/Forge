"""``forge post``: add the auto-approval decision, and approve in ``approve`` mode.

See forge.autoapprove and docs/auto-approval.md.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from forge import autoapprove
from forge.policy import load as load_policy


def add_post_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--author-type", help="GitHub user type of the PR author (User, Bot)")


def _agent_check(args: argparse.Namespace) -> dict[str, Any] | None:
    path = getattr(args, "agent_check", None)
    if not path or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def post_note(args: argparse.Namespace, token: str, gate: str | None) -> str:
    """The auto-approval note for the scorecard; approves too in ``approve`` mode."""
    policy_path = getattr(args, "policy", None)
    if policy_path is None or not policy_path.is_file():
        return ""
    trusted = policy_path.parent.parent
    policy = load_policy(trusted).policy.auto_approve
    if policy.mode == "off":
        return ""
    author_type = getattr(args, "author_type", None)
    note, _ = autoapprove.for_pr(token, args.repository, args.pr, args.sha, gate, policy,
                                 trusted, _agent_check(args), author_type)  # fmt: skip
    return note
