"""``forge agent-commits`` and ``forge score --agent-commits``: which commits in the PR an
agent made, and, with ``--rescore``, what each agent commit did to Compliance. Shown, never
scored or gated. See docs/agent-commits.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from forge import agent_commits, gitutil, provenance
from forge.gitutil import GitError

IDENTITIES = Path(".forge/agent-identities.yaml")


def add_parsers(sub: Any) -> None:
    """Register ``forge agent-commits``."""
    p = sub.add_parser(
        "agent-commits",
        help="Which commits in a PR an agent made, from identities, trailers and line records",
        description="Lists every commit in base..head as agent, mixed, bot or unknown, with "
        "the evidence for each. Shown, never scored or gated.",
    )
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--policy-ref", help="trusted revision for .forge/ (default: --base)")
    _common(p)
    p.add_argument("--rescore", action="store_true",
                   help="score Compliance after each agent commit and its parent")  # fmt: skip
    p.add_argument("--max-scores", type=int, default=20,
                   help="most revisions --rescore scores; the rest are skipped")  # fmt: skip
    p.add_argument("--json", action="store_true", help="print the report as JSON")


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--agent-identities", type=Path,
                   help="YAML of extra agent identities (default: .forge/agent-identities.yaml "
                   "at the base, if present)")  # fmt: skip
    p.add_argument("--agent-registry", type=Path,
                   help="agent registry checkout: is each agent account onboarded?")  # fmt: skip


def add_score_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--agent-commits", action="store_true",
                        help="which commits an agent made; shown, not scored")  # fmt: skip


def identities(repo: Path, target: str, path: Path | None) -> tuple[agent_commits.Identity, ...]:
    """Extra identities from ``path``, else from .forge/agent-identities.yaml on the target
    branch (never the PR's own copy, so a PR can't hide its own agent)."""
    if path is not None:
        return agent_commits.load_identities(path)
    try:
        text = gitutil.run_git(repo, "show", f"{target}:{IDENTITIES.as_posix()}")
    except GitError:
        return ()
    return agent_commits.parse_identities(text, f"{target}:{IDENTITIES.as_posix()}")


def _report(args: argparse.Namespace, base: str, head: str) -> agent_commits.Report:
    trusted = getattr(args, "policy_ref", None) or args.base
    extra = identities(args.repo, trusted, getattr(args, "agent_identities", None))
    sources = provenance.load_files(getattr(args, "agent_trace", None) or [])
    return agent_commits.classify(args.repo, base, head, identities=extra, sources=sources,
                                  registry_root=getattr(args, "agent_registry", None))  # fmt: skip


def run(args: argparse.Namespace) -> int | None:
    if args.command != "agent-commits":
        return None
    try:
        report = _report(args, args.base, args.head)
        if args.rescore:
            target = args.policy_ref or args.base
            agent_commits.rescore(args.repo, report, target, max(1, args.max_scores))
    except (GitError, ValueError) as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    print(report.model_dump_json(indent=2) if args.json else agent_commits.markdown(report))
    return 0


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """The Agent commits section, when asked for. Never re-scores: that is the command's."""
    if not getattr(args, "agent_commits", False):
        return ""
    try:
        return agent_commits.markdown(_report(args, card.base, card.head))
    except (GitError, ValueError) as exc:
        return f"\n> Agent commits: not shown ({exc})\n"
