"""``forge agreement``: grade recorded auto-approval decisions against people and outcomes.

Every scorecard Forge posts with auto-approval on (``dry_run`` or ``approve``) records its
decision in a hidden tag (``autoapprove.markdown``). This command reads that tag from the
scorecard of each recently merged PR, whether a reviewer requested changes, and whether the
merged PR was later reverted or tied to a regression (L1 or L2 in the outcome ledger), and
grades each decision:

=====================  ==========================  ===============================
                       nothing went wrong          changes requested, or reverted
=====================  ==========================  ===============================
Forge would approve    correct approval            wrong approval
Forge held it          unnecessary hold            correct hold
=====================  ==========================  ===============================

It is read-only: it posts nothing and changes no setting. ``--save-history`` keeps what it
fetched (one JSON line per PR) and ``--history`` grades such a file again offline, so the
same history and the same clone give the same report. See docs/agreement.md.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from forge import (
    autoapprove,
    github,
    github_errors,
    github_history,
    outcomes,
    outfile,
    review_history,
)

COMMAND = "agreement"
TAG = re.compile(r"<!-- forge-auto-approval qualifies=(true|false) mode=([a-z_]+) -->")


class AgreementError(ValueError):
    """A history file that can't be read, naming the file and, for a bad row, its line."""


class Recorded(BaseModel):
    """One merged PR: the decision Forge recorded on it and whether review sent it back."""

    pr: int
    sha: str  # the merge commit on the default branch, as GitHub reports it
    qualified: bool
    mode: str  # dry_run or approve, as recorded
    changes_requested: bool  # by a person other than the PR's author


class Skipped(BaseModel):
    """A merged PR that wasn't graded, and why."""

    pr: int
    reason: str


class Report(BaseModel):
    """The graded decisions, their summary, the wrong approvals and what wasn't graded."""

    repository: str
    summary: dict[str, Any]
    graded: list[dict[str, Any]]
    wrong_approvals: list[int]
    skipped: list[Skipped]


# --- reading the decision -------------------------------------------------------------------


def _by_forge(comment: dict[str, Any], poster: str | None) -> bool:
    """Was this comment posted by the account Forge posts with?

    Forge's scorecard starts with its marker, but anyone can write that marker. By default
    only bot accounts (``github-actions[bot]``, a GitHub App) count; ``poster`` names the
    account when the gate posts with a person's token instead.
    """
    body = str(comment.get("body") or "")
    if not body.lstrip().startswith(github.MARKER):
        return False
    user = comment.get("user") or {}
    if poster is not None:
        return str(user.get("login", "")) == poster
    return review_history._is_bot(user)


def _notes_tag(body: str) -> re.Match[str] | None:
    """The decision tag among the notes ``forge post`` writes above the scorecard.

    Only those notes are searched: they stop at the scorecard's first heading, and
    everything below it (findings, paths, quoted text) may come from the PR. Each note is
    Forge's own text, so a tag there starts its line.
    """
    for line in body.splitlines():
        if line.startswith("#"):
            return None
        if found := TAG.match(line):
            return found
    return None


def recorded_decision(
    comments: Iterable[dict[str, Any]], poster: str | None = None
) -> tuple[bool, str] | None:
    """(qualified, mode) from Forge's newest scorecard comment that recorded one, else None.

    Forge updates one scorecard comment on every push, so this is the decision on the PR's
    last scored commit.
    """
    tags = [_notes_tag(str(c.get("body") or "")) for c in comments if _by_forge(c, poster)]
    last = next((t for t in reversed(tags) if t is not None), None)
    return None if last is None else (last.group(1) == "true", last.group(2))


def record(
    pr: dict[str, Any],
    comments: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    poster: str | None = None,
) -> Recorded | Skipped:
    """One merged PR's record, or why it can't be graded."""
    number = int(pr["number"])
    decision = recorded_decision(comments, poster)
    if decision is None:
        return Skipped(pr=number, reason="no recorded auto-approval decision")
    review = review_history.reduce(pr, reviews)
    if review is None:
        return Skipped(pr=number, reason="no merge commit")
    return Recorded(pr=number, sha=review.sha, qualified=decision[0], mode=decision[1],
                    changes_requested=review.changes_requested)  # fmt: skip


def fetch(
    token: str, repository: str, limit: int, poster: str | None = None
) -> tuple[list[Recorded], list[Skipped]]:
    """Records for the ``limit`` most recently updated merged PRs. Read-only."""
    found: list[Recorded] = []
    skipped: list[Skipped] = []
    for pr in github_history.merged_prs(token, repository, limit):
        number = int(pr["number"])
        comments = github_history.pr_comments(token, repository, number)
        if recorded_decision(comments, poster) is None:  # no reviews needed for these
            skipped.append(Skipped(pr=number, reason="no recorded auto-approval decision"))
            continue
        result = record(pr, comments, github.reviews(token, repository, number), poster)
        if isinstance(result, Recorded):
            found.append(result)
        else:
            skipped.append(result)
    return found, skipped


# --- the history file -------------------------------------------------------------------------


def dumps(records: list[Recorded]) -> str:
    """One JSON line per PR, by PR number."""
    return "".join(r.model_dump_json() + "\n" for r in sorted(records, key=lambda r: r.pr))


def _row(path: Path, number: int, line: str) -> Recorded:
    try:
        return Recorded.model_validate_json(line)
    except ValidationError as exc:  # bad JSON too
        raise AgreementError(f"{path}:{number}: not an agreement history row") from exc


def load(path: Path) -> list[Recorded]:
    """The records ``dumps`` wrote. Raises ``AgreementError`` naming the file, and the line
    for a row that isn't a record."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AgreementError(f"{path}: cannot read the history: {exc}") from exc
    lines = enumerate(text.splitlines(), start=1)
    return [_row(path, number, line) for number, line in lines if line.strip()]


# --- grading ----------------------------------------------------------------------------------


def grade(
    repository: str, records: list[Recorded], ledger: dict[str, outcomes.Outcome],
    skipped: list[Skipped] | None = None,
) -> Report:  # fmt: skip
    """Grade each record against review and the outcome ledger.

    A PR a reviewer sent back is graded whatever its outcome. Otherwise its outcome must be
    known: a PR merged inside the ledger's window (censored) may still be reverted, and one
    the clone doesn't have can't be checked, so both are skipped rather than counted as
    "nothing went wrong".
    """
    graded: list[autoapprove.Graded] = []
    left = list(skipped or [])
    seen: set[int] = set()
    for r in sorted(records, key=lambda r: r.pr):
        if r.pr in seen:
            continue
        seen.add(r.pr)
        outcome = ledger.get(r.sha)
        reverted = bool(outcome and outcome.positive)
        if not r.changes_requested and not reverted:
            if outcome is None:
                left.append(Skipped(pr=r.pr, reason="merge commit not in the clone's history"))
                continue
            if outcome.censored:
                left.append(Skipped(pr=r.pr, reason="merged inside the outcome window"))
                continue
        verdict = autoapprove.agreement(r.qualified, r.changes_requested, reverted)
        graded.append(autoapprove.Graded(r.pr, r.qualified, r.changes_requested, reverted,
                                         verdict))  # fmt: skip
    rows = [{"pr": g.pr, "qualified": g.qualified, "changes_requested": g.changes_requested,
             "reverted": g.reverted, "grade": g.grade} for g in graded]  # fmt: skip
    return Report(
        repository=repository,
        summary=autoapprove.summarize(graded),
        graded=rows,
        wrong_approvals=[g.pr for g in graded if g.grade == "wrong approval"],
        skipped=sorted(left, key=lambda s: s.pr),
    )


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def markdown(report: Report) -> str:
    """The report as Markdown: totals, the grade table, wrong approvals, what wasn't graded."""
    s = report.summary
    lines = [
        f"# Auto-approval agreement: {report.repository}",
        "",
        f"{s['decisions']} decision(s) graded; agreement {_pct(s['agreement'])}; "
        f"revert rate of PRs Forge would approve {_pct(s['qualified_revert_rate'])}.",
        "",
        "| | Nothing went wrong | Changes requested or reverted |",
        "|---|---|---|",
        f"| **Forge would approve** | {s['correct approval']} correct approval(s) "
        f"| {s['wrong approval']} wrong approval(s) |",
        f"| **Forge held it** | {s['unnecessary hold']} unnecessary hold(s) "
        f"| {s['correct hold']} correct hold(s) |",
        "",
    ]
    wrong = [g for g in report.graded if g["grade"] == "wrong approval"]
    if wrong:
        lines += ["## Wrong approvals", ""]
        for g in wrong:
            flags = (("changes requested", g["changes_requested"]),
                     ("reverted or regression-linked", g["reverted"]))  # fmt: skip
            why = [w for w, on in flags if on]
            lines.append(f"- #{g['pr']}: {', '.join(why)}")
        lines.append("")
    if report.skipped:
        reasons: dict[str, int] = {}
        for item in report.skipped:
            reasons[item.reason] = reasons.get(item.reason, 0) + 1
        lines += ["## Not graded", ""]
        lines += [f"- {count} PR(s): {reason}" for reason, count in sorted(reasons.items())]
        lines.append("")
    return "\n".join(lines)


# --- the command ------------------------------------------------------------------------------


def add_parsers(sub: Any) -> None:
    """Register ``forge agreement``."""
    p = sub.add_parser(
        COMMAND,
        help="Grade recorded auto-approval decisions of merged PRs against reviewers and reverts",
    )
    p.add_argument("repo", type=Path, help="a local clone of the repository (full history)")
    p.add_argument("--repository", required=True, help="owner/repo on GitHub")
    p.add_argument("--limit", type=int, default=200, help="recently merged PRs to check")
    p.add_argument("--window-days", type=int, default=180,
                   help="days after merge before a PR's outcome counts as known")  # fmt: skip
    p.add_argument("--poster", help="login Forge posts scorecards as, if not a bot account")
    p.add_argument("--history", type=Path, help="grade a saved history file; fetch nothing")
    p.add_argument("--save-history", type=Path, help="write the fetched history here")
    p.add_argument("--json", action="store_true")


def _records(args: argparse.Namespace) -> tuple[list[Recorded], list[Skipped]] | int:
    if args.history is not None:
        try:
            return load(args.history), []
        except AgreementError as exc:
            print(f"forge: {COMMAND}: {exc}", file=sys.stderr)
            return 2
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print(f"forge: {COMMAND} needs FORGE_GITHUB_TOKEN or GITHUB_TOKEN, or --history",
              file=sys.stderr)  # fmt: skip
        return 2
    if args.limit < 1:
        print(f"forge: {COMMAND}: --limit must be at least 1", file=sys.stderr)
        return 2
    if args.save_history is not None and (problem := outfile.check(args.save_history)):
        print(f"forge: {COMMAND}: {problem}", file=sys.stderr)
        return 2
    try:
        found, skipped = fetch(token, args.repository, args.limit, args.poster)
    except (OSError, ValueError) as exc:
        print(f"forge: {COMMAND}: GitHub: {github_errors.describe(exc, (token,))}",
              file=sys.stderr)  # fmt: skip
        return 2
    if args.save_history is not None and (problem := outfile.write(args.save_history,
                                                                   dumps(found))):  # fmt: skip
        print(f"forge: {COMMAND}: {problem}", file=sys.stderr)
        return 2
    return found, skipped


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge agreement``; None for other commands."""
    if args.command != COMMAND:
        return None
    if args.window_days < 1:
        print(f"forge: {COMMAND}: --window-days must be at least 1", file=sys.stderr)
        return 2
    got = _records(args)
    if isinstance(got, int):
        return got
    records, skipped = got
    try:
        ledger = {o.sha: o for o in outcomes.label(args.repo, window_days=args.window_days)}
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", None) or exc
        print(f"forge: {COMMAND}: can't read the history of {args.repo}: {str(detail).strip()}",
              file=sys.stderr)  # fmt: skip
        return 2
    report = grade(args.repository, records, ledger, skipped)
    print(report.model_dump_json(indent=2) if args.json else markdown(report))
    return 0
