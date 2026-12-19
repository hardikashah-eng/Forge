"""``forge post-bitbucket``: the same verdict as ``forge post``, on Bitbucket Cloud.

See forge.bitbucket and docs/bitbucket.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from urllib.error import URLError

from forge import bitbucket, github


def add_parsers(sub: Any) -> None:
    bb = sub.add_parser(
        "post-bitbucket",
        help="Bitbucket Cloud: post the scorecard on the PR and set the build status",
    )
    bb.add_argument("--repository", required=True, help="workspace/repo")
    bb.add_argument("--pr", type=int, required=True)
    bb.add_argument("--sha", required=True, help="PR head commit to set the status on")
    bb.add_argument("--scorecard", type=Path, help="JSON from `forge score --json`")
    bb.add_argument("--markdown", type=Path, help="Markdown from `forge score`")
    bb.add_argument("--target-url", help="link shown on the status, e.g. the pipeline")
    bb.add_argument("--fail-on", choices=["block", "review", "never"], default="block")
    bb.add_argument("--policy", type=Path, help="trusted .forge/policy.yaml")
    bb.add_argument("--registry-required", action="store_true")
    bb.add_argument("--agent-check", type=Path, help="JSON from `forge agent check --json`")


def _card(path: Path | None) -> tuple[str | None, dict[str, Any]]:
    """The gate and the scorecard JSON; a missing or malformed card is no verdict."""
    if not path or not path.is_file():
        return None, {}
    try:
        card = json.loads(path.read_text(encoding="utf-8"))
        gate = str(card["gate"])
    except (ValueError, KeyError):
        return None, {}
    return (gate if gate in ("pass", "review", "block") else None), card


def _comment(auth: str, args: argparse.Namespace, text: str) -> None:
    try:
        url = bitbucket.upsert_pr_comment(auth, args.repository, args.pr, text)
        print(f"forge: scorecard posted to {url}", file=sys.stderr)
    except (URLError, OSError, ValueError) as exc:  # never fail the gate over a comment
        print(f"forge: could not comment on PR #{args.pr}: {exc}", file=sys.stderr)


def run(args: argparse.Namespace) -> int | None:
    if args.command != "post-bitbucket":
        return None
    from forge.cli import _EXIT_ON, _agent_gate, _approval_policy

    try:
        auth = bitbucket.auth_header()
    except bitbucket.AuthError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    gate, card = _card(args.scorecard)
    risk = next((d.get("score") for d in card.get("dimensions", []) if d.get("id") == "risk"),
                None)  # fmt: skip
    gate, note = _agent_gate(args.agent_check, gate, args.registry_required, risk)
    if args.markdown and args.markdown.is_file() and gate is not None:
        _comment(auth, args, note + args.markdown.read_text(encoding="utf-8"))
    state, description = github.status_for(gate, _EXIT_ON[args.fail_on])
    rules = _approval_policy(args.policy)
    if gate == "review" and "review" not in _EXIT_ON[args.fail_on] and rules.required:
        state, description = bitbucket.review_status(
            auth, args.repository, args.pr, args.sha, rules.min_approvals
        )
    bitbucket.set_status(auth, args.repository, args.sha, state, description, args.target_url)
    print(f"forge: status {state} ({description}) on {args.sha[:12]}", file=sys.stderr)
    return 0 if state in ("success", "pending") else 1
