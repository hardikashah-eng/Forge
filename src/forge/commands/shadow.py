"""Shadow mode and verdict feedback.

In shadow mode (``gate.mode: shadow`` in the trusted ``.forge/policy.yaml``) Forge scores
and posts every PR but never holds or fails its status, so a team can compare Forge's
verdicts with what actually happens before turning enforcement on. Every posted scorecard
records its verdict and carries a "Disagree?" link that opens a pre-filled feedback issue.
``forge shadow-report`` grades the recorded verdicts of merged PRs against reverts and
regressions from the outcome ledger, and lists the disagreements people filed.
See docs/shadow-mode.md.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from forge import backtest, github_history, outcomes
from forge.policy import load as load_policy

FEEDBACK_LABEL = "forge-feedback"
VERDICT = re.compile(r"<!-- forge-verdict gate=(pass|review|block) sha=([0-9a-f]+) -->")


def _mode(args: argparse.Namespace) -> str:
    path = getattr(args, "policy", None)
    if path is None or not path.is_file():
        return "enforce"
    return load_policy(path.parent.parent).policy.gate.mode


def feedback_link(repository: str, pr: int, sha: str, gate: str) -> str:
    """A link that opens a pre-filled issue saying the verdict on this commit was wrong."""
    title = f"Forge verdict on #{pr} looks wrong ({gate.upper()} at {sha[:7]})"
    body = (f"PR: #{pr}\nCommit: {sha}\nForge said: {gate.upper()}\n\n"
            "What should it have said, and why?\n")  # fmt: skip
    query = urllib.parse.urlencode({"title": title, "body": body, "labels": FEEDBACK_LABEL})
    return f"https://github.com/{repository}/issues/new?{query}"


def post_note(args: argparse.Namespace, token: str, gate: str | None) -> str:
    """Record the verdict; offer the feedback link; say when nothing is enforced."""
    if gate is None or not all(hasattr(args, k) for k in ("repository", "pr", "sha")):
        return ""
    link = feedback_link(args.repository, args.pr, args.sha, gate)
    tag = f"<!-- forge-verdict gate={gate} sha={args.sha} -->\n"
    if _mode(args) == "shadow":
        return (f"{tag}> 🧪 **Shadow mode:** this verdict is recorded but doesn't hold the "
                f"PR. [Disagree with it?]({link})\n\n")  # fmt: skip
    return f"{tag}> [Disagree with this verdict?]({link})\n\n"


def adjust_status(
    args: argparse.Namespace, gate: str | None, state: str, description: str
) -> tuple[str, str]:
    """In shadow mode the status is always green; its text keeps the real verdict."""
    if _mode(args) != "shadow" or gate is None:
        return state, description
    return "success", f"Forge (shadow): {description}"[:140]


def add_parsers(sub: Any) -> None:
    p = sub.add_parser(
        "shadow-report", help="Grade recorded verdicts of merged PRs against what happened after"
    )
    p.add_argument("repo", type=Path, help="a local clone of the repository (full history)")
    p.add_argument("--repository", required=True, help="owner/repo on GitHub")
    p.add_argument("--limit", type=int, default=200, help="recently merged PRs to check")
    p.add_argument("--window-days", type=int, default=180)
    p.add_argument("--json", action="store_true")


def _own_tag(body: str) -> re.Match[str] | None:
    """The verdict tag Forge wrote in ``body``: at the start of a line, outside code blocks.

    ``post_note`` writes the tag at the start of a line of the scorecard comment. A reply
    that quotes an older scorecard (``> <!-- forge-verdict … -->``), pastes it in a fenced
    or indented code block, or mentions it mid-sentence carries the tag too, but that is a
    stale verdict in someone else's comment, not one Forge recorded there.
    """
    fence = ""
    for line in body.splitlines():
        opener = line.lstrip(" ")[:3]
        if len(line) - len(line.lstrip(" ")) < 4 and opener in ("```", "~~~"):
            fence = "" if fence == opener else fence or opener
            continue
        match = None if fence else VERDICT.match(line)
        if match:
            return match
    return None


def recorded_verdict(comments: list[dict[str, Any]]) -> tuple[str, str] | None:
    """(gate, sha) from the newest scorecard comment that recorded one."""
    found = None
    for comment in comments:
        match = _own_tag(str(comment.get("body") or ""))
        if match:
            found = (match.group(1), match.group(2))
    return found


def _measure(repo: Path, sha: str) -> tuple[int, int, int] | None:
    """(files, lines, churn) of a merged PR, measured in the clone exactly as ``forge
    backtest`` measures them: its merge commit against its first parent."""
    parents = backtest._git(repo, "log", "-1", "--format=%P", sha).split()
    if not parents:
        return None
    files, lines, paths = backtest._size(repo, parents[0], sha)
    return files, lines, backtest._churn(repo, parents[0], paths)


def rows(prs: list[dict[str, Any]], verdicts: dict[int, str],
         ledger: dict[str, outcomes.Outcome],
         repo: Path | None = None) -> list[backtest.Row]:  # fmt: skip
    """Backtest rows for merged PRs that have a recorded verdict and a known outcome.

    GitHub's PR list leaves out additions, deletions and changed files, so with ``repo`` (the
    clone the ledger came from) size and churn are measured there; without it they come from
    the PR objects, when those carry them, and are otherwise 0."""
    out: list[backtest.Row] = []
    for pr in prs:
        number = int(pr["number"])
        outcome = ledger.get(str(pr.get("merge_commit_sha") or ""))
        if number not in verdicts or outcome is None or outcome.censored:
            continue
        measured = _measure(repo, outcome.sha) if repo is not None else None
        files, lines, churn = measured or (
            int(pr.get("changed_files") or 0),
            int(pr.get("additions") or 0) + int(pr.get("deletions") or 0),
            0,
        )
        out.append(backtest.Row(
            sha=outcome.sha[:12], pr=f"#{number}", title=str(pr.get("title", ""))[:100],
            lines_changed=lines, files_changed=files, churn=churn, gate=verdicts[number],
            fingerprint="", positive=outcome.positive, positive_any=outcome.positive_any,
            labels=[f"{lab.level} {lab.kind} by {lab.by}" for lab in outcome.labels],
        ))  # fmt: skip
    return out


def run(args: argparse.Namespace) -> int | None:
    if args.command != "shadow-report":
        return None
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("forge: shadow-report needs FORGE_GITHUB_TOKEN or GITHUB_TOKEN", file=sys.stderr)
        return 2
    ledger = {o.sha: o for o in outcomes.label(args.repo, window_days=args.window_days)}
    prs = github_history.merged_prs(token, args.repository, args.limit)
    verdicts: dict[int, str] = {}
    for pr in prs:
        found = recorded_verdict(
            github_history.pr_comments(token, args.repository, int(pr["number"]))
        )
        if found:
            verdicts[int(pr["number"])] = found[0]
    graded = rows(prs, verdicts, ledger, args.repo)
    feedback = github_history.issues_with_label(token, args.repository, FEEDBACK_LABEL)
    m = backtest.metrics(graded)
    if args.json:
        data = {"metrics": m.model_dump(mode="json"), "feedback": len(feedback),
                "prs": [r.model_dump(mode="json") for r in graded]}  # fmt: skip
        print(json.dumps(data, indent=2))
        return 0
    print(backtest.report(graded, m, f"shadow mode, {args.repository}"))
    print(f"\n{len(feedback)} verdict(s) people marked as wrong (label `{FEEDBACK_LABEL}`):")
    for issue in feedback[:30]:
        print(f"- {issue.get('title')} ({issue.get('html_url')})")
    return 0
