"""The outcome ledger: what happened to each merged PR after it merged.

Labels come only from git history *after* the merge, so they never leak into the score
(which only sees history up to the PR's base). Everything is computed from the repository
alone, offline, with "now" fixed to the newest commit's time, so the same clone always gives
the same ledger. See docs/validation-plan.md §2.

- **L1 reverted** (high confidence): a later commit reverts it (``This reverts commit
  <sha>``, or a PR titled ``Revert "<title>"``).
- **L2 regression-linked** (high): a later message names it as the cause (``regressed in
  #N``, ``introduced by <sha>``, ``caused by #N``).
- **L3 SZZ** (medium): a later bug-fix PR (titled as a fix, naming the issue it fixes, closing
  a bug-labelled issue, or a revert) changed lines that ``git blame`` traces to it
  (``forge.szz``).
- **L4 broke main** (medium): CI on the default branch was green before the merge and red
  after it, and a PR before CI turned green again touched the same files. Needs CI history
  (``forge ci-history``); without it, no L4 labels.
- **FF fixed forward** (medium): a PR titled as a fix changed lines that ``git blame`` traces
  to it, within ``fixed_forward_days`` (default 7). Agent-built repos break this way: nothing
  is reverted, the next PR repairs it. Computed with or without SZZ.
- **R1 changes requested** (medium): a reviewer requested changes, or reviewed it again
  after a push. Needs review history (``forge review-history``). It is a separate label set,
  never part of the headline or ``positive_any``.
A PR merged less than ``window_days`` before "now" is **censored**: its outcome may not be
known yet, and the backtest leaves it out by default.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from forge import szz as szz_trace

if TYPE_CHECKING:
    from forge.review_history import Review

DAY = 86_400
CODE_SUFFIXES = (".py", ".go", ".rs", ".ts", ".tsx", ".c", ".cc", ".cpp", ".cxx", ".h", ".hh",
                 ".hpp", ".hxx")  # fmt: skip

_REVERTS = re.compile(r"This reverts commit ([0-9a-f]{7,40})", re.IGNORECASE)
_REVERT_TITLE = re.compile(r'^Revert "(.+)"', re.IGNORECASE)
_PR_SUFFIX = re.compile(r"\s*\(#(\d+)\)\s*$")
_MERGE_PR = re.compile(r"^Merge pull request #(\d+)\b")
_CAUSE = re.compile(
    r"\b(?:regress(?:ed|ion)\s+(?:in|from|since|introduced\s+(?:in|by))|introduced\s+(?:in|by)"
    r"|caused\s+by|broken\s+(?:in|by))\s+(?:PR\s+)?(?:#(\d+)|([0-9a-f]{7,40})\b)",
    re.IGNORECASE,
)
_FIX = re.compile(r"\b(fix|fixes|fixed|bugfix|hotfix)\b", re.IGNORECASE)

Level = Literal["L1", "L2", "L3", "L4", "FF", "R1"]


class Label(BaseModel):
    level: Level
    kind: str
    by: str  # the first-parent commit (PR) that reverted, blamed or fixed it, 12 characters
    by_title: str
    days: float
    confidence: Literal["high", "medium"]


class Outcome(BaseModel):
    sha: str
    pr: str  # "#123" when the merge names it
    title: str
    merged_at: int  # committer time, seconds since the epoch
    censored: bool
    labels: list[Label] = Field(default_factory=list)

    @property
    def positive(self) -> bool:
        """Reverted or regression-linked: the headline label set (L1 + L2)."""
        return any(lab.level in ("L1", "L2") for lab in self.labels)

    @property
    def positive_any(self) -> bool:
        return any(lab.level != "R1" for lab in self.labels)

    @property
    def positive_review(self) -> bool:
        """Sent back in review (R1): a separate, much more common label set."""
        return any(lab.level == "R1" for lab in self.labels)


@dataclass
class _Pr:
    sha: str
    parent: str | None
    time: int
    title: str
    number: str
    members: list[str] = field(default_factory=list)  # every commit this PR brought in


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def _title(subject: str, body: str) -> tuple[str, str]:
    """(PR title without its "(#N)" suffix, "#N" or "")."""
    merged = _MERGE_PR.match(subject)
    if merged:
        first = next((line.strip() for line in body.splitlines() if line.strip()), subject)
        return first, f"#{merged.group(1)}"
    number = _PR_SUFFIX.search(subject)
    return _PR_SUFFIX.sub("", subject).strip(), f"#{number.group(1)}" if number else ""


def _first_parent_prs(repo: Path, head: str) -> list[_Pr]:
    raw = _git(repo, "log", "--first-parent", "--format=%H%x1f%P%x1f%ct%x1f%s%x1f%b%x1e", head)
    prs: list[_Pr] = []
    for record in raw.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, parents, time, subject, body = record.split("\x1f", 4)
        title, number = _title(subject, body)
        first = parents.split()[0] if parents else None
        prs.append(_Pr(sha, first, int(time), title, number))
    prs.reverse()  # oldest first
    for pr in prs:
        if pr.parent is None:
            pr.members = [pr.sha]
        else:
            pr.members = _git(repo, "rev-list", f"{pr.parent}..{pr.sha}").split()
    return prs


def _messages(repo: Path, head: str) -> dict[str, str]:
    raw = _git(repo, "log", "--format=%H%x1f%B%x1e", head)
    out: dict[str, str] = {}
    for record in raw.split("\x1e"):
        record = record.strip("\n")
        if record:
            sha, message = record.split("\x1f", 1)
            out[sha] = message
    return out


class _Ledger:
    def __init__(self, repo: Path, head: str, window_days: int, szz_days: int) -> None:
        self.repo = repo
        self.window = window_days * DAY
        self.szz_window = szz_days * DAY
        self.prs = _first_parent_prs(repo, head)
        self.now = max((p.time for p in self.prs), default=0)
        self.owner: dict[str, _Pr] = {m: pr for pr in self.prs for m in pr.members}
        self.by_number = {pr.number: pr for pr in self.prs if pr.number}
        self.by_title: dict[str, _Pr] = {}
        for pr in self.prs:
            self.by_title.setdefault(pr.title.lower(), pr)
        self.messages = _messages(repo, head)
        self.labels: dict[str, list[Label]] = {pr.sha: [] for pr in self.prs}
        self.links: list[szz_trace.Link] = []
        self.reverts: set[tuple[str, str]] = set()  # (reverted PR, the PR that reverted it)

    def _resolve_sha(self, prefix: str) -> _Pr | None:
        if prefix in self.owner:
            return self.owner[prefix]
        found = [pr for sha, pr in self.owner.items() if sha.startswith(prefix)]
        return found[0] if len({p.sha for p in found}) == 1 else None

    def _reverted_by_title(self, revert: _Pr, quoted: str) -> _Pr | None:
        """The PR that a PR titled ``Revert "<quoted>"`` reverts.

        Titles repeat ("Bump dependencies", "Update the lockfile"), so this is the latest PR
        with that title merged before the revert, not the first one in history. A ``(#N)``
        inside the quotes (GitHub's revert of a squash merge) picks that PR when its title
        matches too.
        """
        title = _PR_SUFFIX.sub("", quoted).strip().lower()
        if title not in self.by_title:
            return None
        earlier = [p for p in self.prs[: self.prs.index(revert)] if p.title.lower() == title]
        number = _PR_SUFFIX.search(quoted)
        named = [p for p in earlier if number and p.number == f"#{number.group(1)}"]
        pool = named or earlier
        return pool[-1] if pool else None

    def _add(self, target: _Pr, source: _Pr, level: Level, kind: str, limit: int) -> None:
        delta = source.time - target.time
        if target.sha == source.sha or delta < 0 or delta > limit:
            return
        if any(lab.by == source.sha[:12] and lab.level == level for lab in self.labels[target.sha]):
            return
        self.labels[target.sha].append(
            Label(level=level, kind=kind, by=source.sha[:12], by_title=source.title[:100],
                  days=round(delta / DAY, 2),
                  confidence="high" if level in ("L1", "L2") else "medium")
        )  # fmt: skip

    def reverts_and_causes(self) -> None:
        for sha, message in sorted(self.messages.items()):
            source = self.owner.get(sha)
            if source is None:
                continue
            for match in _REVERTS.finditer(message):
                target = self._resolve_sha(match.group(1).lower())
                if target:
                    self.reverts.add((target.sha, source.sha))
                    self._add(target, source, "L1", "reverted", self.window)
            for match in _CAUSE.finditer(message):
                number, prefix = match.group(1), match.group(2)
                target = self.by_number.get(f"#{number}") if number else (
                    self._resolve_sha(prefix.lower()) if prefix else None)  # fmt: skip
                if target:
                    self._add(target, source, "L2", "regression-linked", self.window)
        for pr in self.prs:
            title = _REVERT_TITLE.match(pr.title)
            if title:
                target = self._reverted_by_title(pr, title.group(1))
                if target:
                    self.reverts.add((target.sha, pr.sha))
                    self._add(target, pr, "L1", "reverted", self.window)

    def _fixes(self, bug_issues: frozenset[int]) -> list[tuple[_Pr, szz_trace.Reason]]:
        """Bug-fix PRs and why: titled as a fix, naming the issue it fixes, closing an issue
        labelled as a bug, or reverting another PR (SZZ only: a revert isn't a fix forward)."""
        fixes: list[tuple[_Pr, szz_trace.Reason]] = []
        for pr in self.prs:
            if pr.parent is None:
                continue
            message = self.messages.get(pr.sha, "")
            reason: szz_trace.Reason | None
            if _REVERT_TITLE.match(pr.title) or _REVERTS.search(message):
                reason = "revert"
            elif _FIX.search(pr.title):
                reason = "title"
            else:
                reason = szz_trace.issue_reason(message, bug_issues)
            if reason:
                fixes.append((pr, reason))
        return fixes

    def _link(self, fix: _Pr, reason: szz_trace.Reason, target: _Pr, line: szz_trace.Line,
              origin: szz_trace.Origin) -> szz_trace.Link:  # fmt: skip
        return szz_trace.Link(
            fix=fix.sha, fix_pr=fix.number, fix_title=fix.title[:100], fix_time=fix.time,
            reason=reason, target=target.sha, target_pr=target.number,
            target_title=target.title[:100], target_time=target.time,
            lag_days=round((fix.time - target.time) / DAY, 2), path=line.path, line=line.line,
            text=line.text[:200], origin_path=origin.path, origin_line=origin.line,
        )  # fmt: skip

    def trace_fixes(self, szz: bool = True, fixed_forward_days: int = 7, max_files: int = 10,
                    bug_issues: frozenset[int] = frozenset()) -> None:  # fmt: skip
        """L3 (SZZ, within ``szz_days``) and FF (within ``fixed_forward_days``) from one blame
        pass over the bug-fix PRs (see ``forge.szz``). Each blamed line is kept in
        ``self.links``. A revert's SZZ link to the PR it reverted is already its L1 label."""
        ff_window = fixed_forward_days * DAY
        for fix, reason in self._fixes(bug_issues):
            ff = fixed_forward_days > 0 and reason != "revert"
            recent = ff and any(0 < fix.time - p.time <= ff_window for p in self.prs)
            if not szz and not recent:
                continue
            targets: dict[str, _Pr] = {}
            parent = fix.parent or fix.sha
            for line, origin in szz_trace.trace(self.repo, parent, fix.sha, CODE_SUFFIXES,
                                                max_files):  # fmt: skip
                target = self.owner.get(origin.sha)
                if target is None or target.sha == fix.sha or target.time > fix.time:
                    continue
                targets[target.sha] = target
                self.links.append(self._link(fix, reason, target, line, origin))
            for target in sorted(targets.values(), key=lambda p: p.sha):
                if szz and (target.sha, fix.sha) not in self.reverts:
                    self._add(target, fix, "L3", "szz", self.szz_window)
                if ff:
                    self._add(target, fix, "FF", "fixed-forward", ff_window)

    def broke_main(self, ci: dict[str, str], days: int = 7) -> None:
        """L4: green before the merge, red after it, and a PR before CI was green again
        touched the same files. ``ci`` maps a commit to ``success`` or ``failure``."""
        ordered = sorted(self.prs, key=lambda p: p.time)
        for i, pr in enumerate(ordered):
            before = next((ci[p.sha] for p in reversed(ordered[:i]) if p.sha in ci), None)
            if ci.get(pr.sha) != "failure" or before != "success":
                continue
            files = set(_changed(self.repo, pr))
            for later in ordered[i + 1 :]:
                if later.time - pr.time > days * DAY:
                    break
                if files & set(_changed(self.repo, later)):
                    self._add(pr, later, "L4", "broke-main", days * DAY)
                    break
                if ci.get(later.sha) == "success":
                    break

    def sent_back(self, reviews: dict[str, Review]) -> None:
        """R1: a reviewer requested changes or reviewed again after a push."""
        for pr in self.prs:
            record = reviews.get(pr.sha)
            if record is None or not record.sent_back:
                continue
            kind = "changes-requested" if record.changes_requested else "re-reviewed"
            rounds = f"{record.review_rounds} review round(s)"
            r1 = Label(level="R1", kind=kind, by=f"#{record.pr}", by_title=rounds, days=0,
                       confidence="medium")  # fmt: skip
            self.labels[pr.sha].append(r1)

    def outcomes(self) -> list[Outcome]:
        return [
            Outcome(sha=pr.sha, pr=pr.number, title=pr.title[:100], merged_at=pr.time,
                    censored=self.now - pr.time < self.window,
                    labels=sorted(self.labels[pr.sha], key=lambda lab: (lab.level, lab.by)))
            for pr in self.prs
        ]  # fmt: skip


def szz_links(repo: Path, head: str = "HEAD", szz_days: int = 365, max_files: int = 10,
              bug_issues: frozenset[int] = frozenset()) -> list[szz_trace.Link]:  # fmt: skip
    """The blamed lines behind every L3 (SZZ) label of the PRs reachable from ``head``, sorted.

    ``head`` is the cutoff: only fixes that are ancestors of it count, and each fix is blamed
    at its own parent, so later history never changes a link that exists at ``head``."""
    ledger = _Ledger(repo, head, 0, szz_days)
    ledger.reverts_and_causes()
    ledger.trace_fixes(True, 0, max_files, bug_issues)
    labelled = {(sha, lab.by) for sha, labs in ledger.labels.items() for lab in labs
                if lab.level == "L3"}  # fmt: skip
    links = [link for link in ledger.links if (link.target, link.fix[:12]) in labelled]
    return sorted(links, key=lambda k: (k.fix_time, k.fix, k.target, k.path, k.line))


def _changed(repo: Path, pr: _Pr) -> list[str]:
    if pr.parent is None:
        return []
    # -z: raw paths, not C-quoted ones (same as gitpaths.split_paths, inlined so this file
    # keeps its imports unchanged for the open PRs that edit them).
    raw = _git(repo, "diff", "-z", "--name-only", pr.parent, pr.sha)
    return [path for path in raw.split("\0") if path]


def label(repo: Path, head: str = "HEAD", window_days: int = 180, szz_days: int = 365,
          szz: bool = True, fixed_forward_days: int = 7,
          ci: dict[str, str] | None = None,
          reviews: dict[str, Review] | None = None) -> list[Outcome]:  # fmt: skip
    """The outcome of every first-parent commit (merged PR) reachable from ``head``."""
    ledger = _Ledger(repo, head, window_days, szz_days)
    ledger.reverts_and_causes()
    ledger.trace_fixes(szz, fixed_forward_days)
    if ci:
        ledger.broke_main(ci)
    if reviews:
        ledger.sent_back(reviews)
    return ledger.outcomes()
