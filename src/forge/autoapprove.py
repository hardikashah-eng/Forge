"""Risk-based auto-approval: approve the PRs a person would only rubber-stamp.

Deterministic, and off by default. ``decide`` says whether a PR qualifies under the
trusted policy (``auto_approve`` in ``.forge/policy.yaml``) and lists every reason it
doesn't. ``agreement`` grades a decision against what people did and what happened later,
so a repo can run in dry run until the decisions match its reviewers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from forge import codeowners, globs
from forge.dimensions.risk import criticality
from forge.policy import AutoApprovePolicy

REVIEW_MARKER = "<!-- forge-auto-approval-review -->"
DEFAULT_CRITICALITY = 0.2
# GitHub's list of a PR's files stops at 3,000 entries, without saying it stopped.
GITHUB_LISTED_FILES = 3000

Grade = Literal["correct approval", "wrong approval", "correct hold", "unnecessary hold"]


@dataclass
class Decision:
    qualifies: bool
    reasons: list[str] = field(default_factory=list)  # why not, when it doesn't
    max_criticality: float | None = None


def load_profile(root: Path) -> dict[str, Any] | None:
    """The reviewed risk profile from a trusted checkout, if there is one."""
    path = root / ".forge" / "risk-profile.yaml"
    if not path.is_file():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else None


def codeowners_patterns(root: Path) -> list[str]:
    """CODEOWNERS paths as Forge globs (any owned path is protected).

    Reads the file GitHub uses: the first of ``.github/``, the root and ``docs/``.
    """
    for rel in codeowners.LOCATIONS:
        path = root / rel
        if path.is_file():
            return codeowners.globs(path.read_text(encoding="utf-8"))
    return []


def decide(
    policy: AutoApprovePolicy,
    gate: str | None,
    paths: list[str],
    lines_changed: int,
    author: Literal["agent", "person"],
    agent_allowed: bool,
    profile: dict[str, Any] | None,
    codeowned: list[str],
) -> Decision:
    """Whether a PR qualifies for auto-approval. Every failed condition is listed."""
    reasons: list[str] = []
    if policy.mode == "off":
        return Decision(False, ["auto-approval is off"])
    if gate != "pass":
        reasons.append(f"the gate is {gate.upper() if gate else 'not scored'}, not PASS")
    if policy.authors == "onboarded_agents" and not (author == "agent" and agent_allowed):
        reasons.append("only onboarded agents' PRs qualify, and this author isn't one")
    elif policy.authors == "people" and author != "person":
        reasons.append("only people's PRs qualify")
    elif author == "agent" and not agent_allowed:
        reasons.append("the agent isn't onboarded or is over its risk budget")
    if lines_changed > policy.max_lines:
        reasons.append(f"{lines_changed} lines changed, over the limit of {policy.max_lines}")
    protected = [p for p in paths if globs.match_any(p, policy.protected_paths)]
    if policy.codeowners_protected:
        protected += [p for p in paths if p not in protected and globs.match_any(p, codeowned)]
    if protected:
        shown = ", ".join(f"`{p}`" for p in sorted(protected)[:5])
        reasons.append(f"touches protected paths: {shown}")
    top: float | None = None
    if profile is None:
        reasons.append("no reviewed risk profile (.forge/risk-profile.yaml) to say what's safe")
    elif paths:
        scored = {p: criticality(profile, p, DEFAULT_CRITICALITY) for p in paths}
        top = max(scored.values())
        if top > policy.max_criticality:
            worst = max(scored, key=lambda p: (scored[p], p))
            reasons.append(f"`{worst}` has criticality {top:g}, over {policy.max_criticality:g}")
    if not paths:
        reasons.append("no changed files")
    return Decision(not reasons, reasons, top)


def markdown(decision: Decision, mode: str) -> str:
    """The scorecard note; its first line records the decision for ``agreement`` later."""
    tag = f"<!-- forge-auto-approval qualifies={str(decision.qualifies).lower()} mode={mode} -->"
    if decision.qualifies and mode == "dry_run":
        text = "🤖 **Auto-approval (dry run):** would approve: low risk, every condition met."
    elif decision.qualifies:
        text = "🤖 **Auto-approval:** approved: low risk, every condition met. A person merges."
    else:
        text = f"🧑 **Auto-approval:** needs a person: {'; '.join(decision.reasons)}."
    return f"{tag}\n> {text}\n\n"


def recorded(comment: str) -> bool | None:
    """The decision a scorecard comment recorded: qualified or not, None if none."""
    match = re.search(r"<!-- forge-auto-approval qualifies=(true|false)", comment)
    return None if match is None else match.group(1) == "true"


def agreement(qualified: bool, changes_requested: bool, reverted: bool) -> Grade:
    """Grade one decision against people and outcomes.

    A qualifying PR that a person asked to change, or that was later reverted, was a wrong
    approval; a held PR that merged without requested changes and stayed was an unnecessary
    hold.
    """
    bad = changes_requested or reverted
    if qualified:
        return "wrong approval" if bad else "correct approval"
    return "correct hold" if bad else "unnecessary hold"


def author_of(
    agent_check: object, author_type: str | None
) -> tuple[Literal["agent", "person"], bool]:
    """Who wrote the PR, by the registry check and GitHub's user type, and whether an agent
    author may be auto-approved.

    Fails closed. Only a JSON ``true`` ``allowed`` for a named, registered agent allows it:
    the string ``"false"``, a number or a missing value doesn't, and neither does
    ``allowed`` for a login the registry doesn't know (``unregistered_agent: pass`` lets its
    PR through the gate, but it isn't onboarded). A ``Bot`` author is an agent even when
    the check names none, and a check that isn't a JSON object counts as an agent that
    isn't allowed.
    """
    if agent_check is None:
        return ("agent" if author_type == "Bot" else "person"), False
    if not isinstance(agent_check, dict):
        return "agent", False
    name = agent_check.get("agent")
    is_agent = bool(name) or author_type == "Bot"
    allowed = agent_check.get("allowed") is True and isinstance(name, str) and bool(name)
    return ("agent" if is_agent else "person"), allowed


def for_pr(
    token: str,
    repository: str,
    pr: int,
    sha: str,
    gate: str | None,
    policy: AutoApprovePolicy,
    trusted_root: Path,
    agent_check: dict[str, Any] | None,
    author_type: str | None,
) -> tuple[str, Decision]:
    """Decide for one PR on GitHub and, in ``approve`` mode, approve its exact commit.

    Returns the scorecard note and the decision. Approval problems never fail the gate;
    they are reported in the note and the PR waits for a person.
    """
    from forge import github  # GitHub only here; ``decide`` stays offline and pure

    files = github.pr_files(token, repository, pr)
    paths = sorted({f["filename"] for f in files} | {f["previous_filename"] for f in files
                                                     if f.get("previous_filename")})  # fmt: skip
    lines = sum(int(f.get("additions", 0)) + int(f.get("deletions", 0)) for f in files)
    author, allowed = author_of(agent_check, author_type)
    decision = decide(policy, gate, paths, lines, author, allowed or author == "person",
                      load_profile(trusted_root), codeowners_patterns(trusted_root))  # fmt: skip
    if len(files) >= GITHUB_LISTED_FILES:  # the files past GitHub's limit went unchecked
        unseen = (f"GitHub lists only the first {GITHUB_LISTED_FILES:,} changed files, "
                  "so the rest can't be checked")  # fmt: skip
        decision = Decision(False, [*decision.reasons, unseen], decision.max_criticality)
    note = markdown(decision, policy.mode)
    if decision.qualifies and policy.mode == "approve":
        try:
            done = any(r.get("commit_id") == sha and r.get("state") == "APPROVED"
                       and REVIEW_MARKER in (r.get("body") or "")
                       for r in github.reviews(token, repository, pr))  # fmt: skip
            if not done:
                body = (f"{REVIEW_MARKER}\nForge auto-approval: every gate passed, "
                        "low-risk paths only, author allowed.")  # fmt: skip
                github.approve(token, repository, pr, sha, body)
        except OSError as exc:  # urllib errors are OSErrors; never fail the gate over this
            note += (f"> ⚠️ Forge could not approve ({exc}). Check that the repository lets "
                     "GitHub Actions approve pull requests.\n\n")  # fmt: skip
    else:
        note += withdraw(token, repository, pr, sha)
    return note, decision


def stale_approvals(reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Forge's own approving reviews that still count: approved, by a bot, with the marker.

    Called when Forge doesn't approve the PR's current commit, so every one of them is
    stale. A person's approval, or another bot's, is never one of them.
    """
    return [r for r in reviews
            if r.get("state") == "APPROVED" and REVIEW_MARKER in (r.get("body") or "")
            and ((r.get("user") or {}).get("type") == "Bot"
                 or str((r.get("user") or {}).get("login", "")).endswith("[bot]"))]  # fmt: skip


def withdraw(token: str, repository: str, pr: int, sha: str) -> str:
    """Dismiss Forge's earlier approvals of a PR whose current commit it doesn't approve.

    GitHub keeps counting an approval of an earlier commit unless branch protection
    dismisses stale approvals, so without this a PR approved while it was low risk stays
    approved after a push that needs a person. Returns a scorecard note; problems are
    reported there and never fail the gate.
    """
    from forge import github

    try:
        stale = stale_approvals(github.reviews(token, repository, pr))
    except OSError as exc:
        return f"> ⚠️ Forge could not check for its earlier approvals ({exc}).\n\n"
    if not stale:
        return ""
    shown = ", ".join(sorted({f"`{str(r.get('commit_id') or '?')[:7]}`" for r in stale}))
    message = f"Forge doesn't approve {sha[:7]}, the PR's current commit; it needs a person."
    try:
        for review in stale:
            github.dismiss_review(token, repository, pr, int(review["id"]), message)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        return (f"> ⚠️ Forge could not withdraw its earlier approval of {shown} ({exc}). "
                "It still counts toward merging: dismiss it, or turn on the branch "
                "protection setting that dismisses stale approvals.\n\n")  # fmt: skip
    return f"> Forge withdrew its earlier approval of {shown}: it doesn't approve this commit.\n\n"


@dataclass
class Graded:
    pr: int
    qualified: bool
    changes_requested: bool
    reverted: bool
    grade: Grade


def summarize(graded: list[Graded]) -> dict[str, Any]:
    """Counts per grade, how often the decisions agreed with people and outcomes, and the
    revert rate of PRs that qualified."""
    grades = ("correct approval", "wrong approval", "correct hold", "unnecessary hold")
    counts = {g: sum(1 for x in graded if x.grade == g) for g in grades}
    qualified = [x for x in graded if x.qualified]
    return {
        "decisions": len(graded),
        **counts,
        "agreement": round((counts["correct approval"] + counts["correct hold"]) / len(graded), 4)
        if graded else None,
        "qualified_revert_rate": round(sum(x.reverted for x in qualified) / len(qualified), 4)
        if qualified else None,
    }  # fmt: skip
