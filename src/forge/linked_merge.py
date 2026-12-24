"""Linked PRs merge together or not at all.

``forge changeset`` decides *whether* a set of linked PRs may merge. This module holds
*when*: every member's ``Forge linked merge`` status stays pending (or failed) until every
member is approved, green and mergeable at the head commits the change-set verdict scored.
A push to any member changes the set fingerprint, which resets every member; a member that
merges while the set isn't ready is detected and the set is flagged as broken on the others.

Forge never merges anything. It reads each PR from its host, decides, then sets one commit
status and one comment per PR. The decision (:func:`evaluate`) is a pure function of what
it read, so re-runs are idempotent and the logic is tested offline.

See docs/linked-merge.md and docs/design/2026-12-21-linked-merge.md.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from forge import gitlab, http, mdtable
from forge.changeset import Changeset, Member

CONTEXT = "Forge linked merge"
MARKER = "<!-- forge-linked-merge -->"
TAG = "Forge set "  # every status description starts "Forge set <fingerprint[:12]>: "
GITHUB_API = "https://api.github.com"
DEFAULT_TRUSTED = ("github-actions[bot]",)

Host = Literal["github", "gitlab"]
PrState = Literal["open", "merged", "closed"]
Outcome = Literal["ready", "merging", "complete", "waiting", "stale", "blocked", "broken"]
GOOD = ("ready", "merging", "complete")


@dataclass(frozen=True)
class Ref:
    """Where a member lives: a GitHub PR or a GitLab merge request."""

    host: Host
    repository: str  # owner/repo or group/project
    number: int

    @property
    def label(self) -> str:
        return f"{self.repository}{'#' if self.host == 'github' else '!'}{self.number}"

    @property
    def key(self) -> str:
        return f"{self.host}:{self.label}"


def ref_of(member: Member) -> Ref:
    """The PR a manifest member points at; a member must name exactly one."""
    if member.repository and member.pr:
        return Ref("github", member.repository, member.pr)
    if member.gitlab_project and member.mr:
        return Ref("gitlab", member.gitlab_project, member.mr)
    raise ValueError(f"{member.name}: set `repository` and `pr` (GitHub) or "
                     "`gitlab_project` and `mr` (GitLab) to gate its merge")  # fmt: skip


@dataclass(frozen=True)
class OwnStatus:
    """Forge's latest trusted ``Forge linked merge`` status on a commit (GitHub names)."""

    state: str
    description: str


@dataclass(frozen=True)
class MemberState:
    """One member PR as its host reports it now."""

    name: str
    ref: Ref
    state: PrState
    head: str
    draft: bool = False
    approved_by: tuple[str, ...] = ()  # people other than the author, at ``head``
    changes_requested_by: tuple[str, ...] = ()
    failing: tuple[str, ...] = ()  # checks and statuses, ours left out
    running: tuple[str, ...] = ()
    mergeable: bool | None = True  # None: the host hasn't computed it yet
    behind: bool = False
    own_status: OwnStatus | None = None


@dataclass(frozen=True)
class Rules:
    min_approvals: int = 1


class MemberDecision(BaseModel):
    name: str
    label: str
    pr_state: PrState
    head: str
    scored_head: str
    ready: bool
    blockers: list[str]
    status: str | None  # GitHub-style state to set on ``head``; None once merged or closed
    description: str


class Decision(BaseModel):
    link: str
    outcome: Outcome
    headline: str
    fingerprint: str  # over link and every member's (host, repo, PR, head SHA)
    verdict_fingerprint: str
    verdict_gate: str
    order: list[str]
    members: list[MemberDecision]


def merge_order(members: list[Member]) -> list[str]:
    """Members in the order to merge them: ``merge_after`` first, then manifest order."""
    names = [m.name for m in members]
    after = {m.name: list(m.merge_after) for m in members}
    for name, deps in after.items():
        for dep in deps:
            if dep not in after:
                raise ValueError(f"{name}: merge_after names {dep!r}, which isn't in the set")
    order: list[str] = []
    while len(order) < len(names):
        ready = [n for n in names if n not in order and all(d in order for d in after[n])]
        if not ready:
            stuck = ", ".join(n for n in names if n not in order)
            raise ValueError(f"merge_after has a cycle among: {stuck}")
        order.append(ready[0])
    return order


def fingerprint(link: str, states: list[MemberState]) -> str:
    """The set fingerprint: a push to any member changes it, which resets every member."""
    payload = {"link": link, "members": sorted([s.ref.key, s.head] for s in states)}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def describe(fp: str, summary: str) -> str:
    """A status description that keeps the set fingerprint whatever the host truncates."""
    return f"{TAG}{fp[:12]}: {summary}"[:140]


def tag_of(description: str) -> str | None:
    """The 12-character set fingerprint a status description was written for."""
    if not description.startswith(TAG):
        return None
    tag = description[len(TAG) : len(TAG) + 12]
    return tag if len(tag) == 12 else None


def _short(sha: str) -> str:
    return sha[:7]


def _blockers(s: MemberState, rules: Rules) -> tuple[list[str], list[str]]:
    """(hard, soft) reasons this open member isn't ready. Hard ones need a fix; soft ones a
    person or a machine to finish something."""
    hard: list[str] = []
    soft: list[str] = []
    if s.draft:
        soft.append("is a draft")
    if s.changes_requested_by:
        hard.append("changes requested by " + ", ".join(sorted(s.changes_requested_by)))
    need = rules.min_approvals - len(s.approved_by)
    if need > 0:
        soft.append(f"needs {need} more approval(s) of {_short(s.head)}")
    if s.failing:
        hard.append("failing: " + ", ".join(sorted(s.failing)))
    if s.running:
        soft.append("still running: " + ", ".join(sorted(s.running)))
    if s.mergeable is False:
        hard.append("has merge conflicts")
    elif s.mergeable is None:
        soft.append("mergeability not computed yet")
    if s.behind:
        soft.append("is behind its base branch")
    return hard, soft


def _merged_with_set(s: MemberState, fp: str) -> bool:
    own = s.own_status
    return own is not None and own.state == "success" and tag_of(own.description) == fp[:12]


def evaluate(cs: Changeset, states: list[MemberState], rules: Rules | None = None) -> Decision:
    """Decide every member's linked-merge status from the verdict and the hosts' state."""
    rules = rules or Rules()
    names = [m.member.name for m in cs.members]
    by_name = {s.name: s for s in states}
    if sorted(by_name) != sorted(names):
        raise ValueError("the PR states don't match the change set's members")
    order = merge_order([m.member for m in cs.members])
    scored = {m.member.name: m.scorecard.head for m in cs.members}
    fp = fingerprint(cs.link, states)
    ordered = [by_name[n] for n in order]
    open_ = [s for s in ordered if s.state == "open"]
    merged = [s for s in ordered if s.state == "merged"]

    reasons: dict[str, list[str]] = {s.name: [] for s in ordered}
    broken: list[str] = []
    for s in ordered:
        if s.state == "closed":
            broken.append(f"{s.name} ({s.ref.label}) was closed without merging")
        elif s.state == "merged" and not _merged_with_set(s, fp):
            own = s.own_status
            if own is not None and own.state == "success" and tag_of(own.description):
                why = "merged while the set was ready, but another member changed after it"
            else:
                why = f"merged alone at {_short(s.head)}, before the whole set was ready"
            broken.append(f"{s.name} ({s.ref.label}) {why}")
    stale = [s for s in ordered if s.head != scored[s.name]]

    outcome: Outcome
    state: str
    if broken:
        outcome, state = "broken", "failure"
        headline = "set broken: " + "; ".join(broken)
    elif not open_:
        outcome, state = "complete", "success"
        headline = "complete: every member merged together"
    elif stale:
        outcome, state = "stale", "pending"
        first = stale[0]
        headline = (f"re-score the set: {first.name} ({first.ref.label}) moved to "
                    f"{_short(first.head)} after the verdict scored "
                    f"{_short(scored[first.name])}")  # fmt: skip
        if len(stale) > 1:
            headline += f" (+{len(stale) - 1} more)"
        for s in stale:
            reasons[s.name].append(f"moved since the verdict (scored {_short(scored[s.name])})")
    elif cs.gate == "block":
        outcome, state = "blocked", "failure"
        headline = "the change set's verdict is BLOCK: no member merges"
    else:
        any_hard = False
        for s in open_:
            hard, soft = _blockers(s, rules)
            reasons[s.name] = hard + soft
            any_hard = any_hard or bool(hard)
        waiting = [s for s in open_ if reasons[s.name]]
        if waiting:
            outcome, state = "waiting", ("failure" if any_hard else "pending")
            first = waiting[0]
            headline = f"waiting on {first.name} ({first.ref.label}): {reasons[first.name][0]}"
            extra = len(reasons[first.name]) - 1 + len(waiting) - 1
            if extra:
                headline += f" (+{extra} more)"
        elif merged:
            outcome, state = "merging", "success"
            headline = (f"merging: {', '.join(s.name for s in merged)} merged; "
                        f"merge {open_[0].name} next")  # fmt: skip
        else:
            outcome, state = "ready", "success"
            headline = "ready: merge in order " + " → ".join(order)

    members = [
        MemberDecision(
            name=s.name,
            label=s.ref.label,
            pr_state=s.state,
            head=s.head,
            scored_head=scored[s.name],
            ready=s.state == "merged" or (s.state == "open" and not reasons[s.name]),
            blockers=reasons[s.name],
            status=state if s.state == "open" else None,
            description=describe(fp, headline) if s.state == "open" else "",
        )
        for s in ordered
    ]
    return Decision(link=cs.link, outcome=outcome, headline=headline, fingerprint=fp,
                    verdict_fingerprint=cs.fingerprint, verdict_gate=cs.gate, order=order,
                    members=members)  # fmt: skip


_LABELS = {
    "ready": "✅ READY",
    "merging": "🔀 MERGING",
    "complete": "✅ COMPLETE",
    "waiting": "⏳ WAITING",
    "stale": "🔁 RE-SCORE",
    "blocked": "⛔ BLOCK",
    "broken": "💥 BROKEN",
}


def markdown(d: Decision) -> str:
    """The comment Forge keeps on every member PR."""
    lines = [
        f"## Forge linked merge `{d.link}` · {_LABELS[d.outcome]}",
        "",
        d.headline[:1].upper() + d.headline[1:] + ".",
        "",
        "These PRs merge **together or not at all**. Each one's *Forge linked merge* status "
        "stays pending until every member is approved, green and mergeable at the commits "
        "the change set scored; a push to any member resets all of them. Forge never "
        "merges: merge them yourself, in this order, while every status is green.",
        "",
        "| # | Member | PR | Head | Scored | State | Blocking |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, m in enumerate(d.members, 1):
        state = {"merged": "merged", "closed": "closed"}.get(
            m.pr_state, "ready" if m.ready else "not ready"
        )
        blocking = mdtable.cell("; ".join(m.blockers)) or "—"
        name, label = mdtable.cell(m.name), mdtable.cell(m.label)
        lines.append(f"| {i} | {name} | {label} | `{m.head[:7]}` | `{m.scored_head[:7]}` "
                     f"| {state} | {blocking} |")  # fmt: skip
    lines += [
        "",
        f"<sub>set fingerprint `{d.fingerprint[:12]}` · change-set verdict "
        f"{d.verdict_gate.upper()} `{d.verdict_fingerprint[:12]}`</sub>",
    ]
    return "\n".join(lines) + "\n"


class Provider(Protocol):
    """What a code host does for the linked-merge gate."""

    def fetch(self, name: str, ref: Ref) -> MemberState: ...

    def set_status(self, ref: Ref, sha: str, state: str, description: str,
                   target_url: str | None) -> None: ...  # fmt: skip

    def upsert_comment(self, ref: Ref, markdown: str) -> bool: ...


Request = Callable[[str, str, dict[str, Any] | None], Any]  # (method, url, body) -> JSON


def _is_own_comment(body: Any) -> bool:
    """Whether a comment is Forge's own linked-merge comment.

    Forge writes the marker as the comment's first line, so only a body that starts with it
    is Forge's. A reply that quotes or pastes the comment carries the marker further down
    and is someone else's: editing it would overwrite their words.
    """
    return str(body or "").lstrip().startswith(MARKER)


def review_summary(
    reviews: list[dict[str, Any]], author: str, head: str
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(approved at ``head``, changes requested), from each person's latest review.

    The author and bots don't count; comments don't change a person's review.
    """
    latest: dict[str, dict[str, Any]] = {}
    for review in reviews:  # oldest first
        login = str((review.get("user") or {}).get("login", ""))
        if not login or login == author or login.endswith("[bot]"):
            continue
        if review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[login] = review
    approved = sorted(u for u, r in latest.items()
                      if r.get("state") == "APPROVED" and r.get("commit_id") == head)  # fmt: skip
    changes = sorted(u for u, r in latest.items() if r.get("state") == "CHANGES_REQUESTED")
    return tuple(approved), tuple(changes)


@dataclass
class GitHubProvider:
    """GitHub pull requests through the REST API (``request`` is injected for tests)."""

    request: Request
    trusted_creators: tuple[str, ...] = DEFAULT_TRUSTED
    ignore: tuple[str, ...] = ()

    def _get(self, url: str) -> Any:
        return self.request("GET", url, None)

    def fetch(self, name: str, ref: Ref) -> MemberState:
        base = f"{GITHUB_API}/repos/{ref.repository}"
        pr = self._get(f"{base}/pulls/{ref.number}")
        head = str(pr["head"]["sha"])
        author = str((pr.get("user") or {}).get("login", ""))
        state: PrState = "merged" if pr.get("merged") or pr.get("merged_at") else (
            "open" if pr.get("state") == "open" else "closed")  # fmt: skip
        reviews = http.numbered_pages(self._get, f"{base}/pulls/{ref.number}/reviews")
        approved, changes = review_summary(reviews, author, head)
        failing: list[str] = []
        running: list[str] = []
        own: OwnStatus | None = None
        seen: set[str] = set()
        for entry in http.numbered_pages(self._get, f"{base}/commits/{head}/statuses"):
            context = str(entry.get("context", ""))
            if context == CONTEXT:  # newest first: the latest one Forge itself set
                creator = str((entry.get("creator") or {}).get("login", ""))
                if own is None and creator in self.trusted_creators:
                    own = OwnStatus(str(entry["state"]), str(entry.get("description") or ""))
                continue
            if context in seen or context in self.ignore:
                continue
            seen.add(context)
            if entry.get("state") in ("failure", "error"):
                failing.append(context)
            elif entry.get("state") == "pending":
                running.append(context)
        for run in self._check_runs(f"{base}/commits/{head}/check-runs"):
            run_name = str(run.get("name", ""))
            if run_name == CONTEXT or run_name in self.ignore:
                continue
            if run.get("status") != "completed":
                running.append(run_name)
            elif run.get("conclusion") not in ("success", "neutral", "skipped"):
                failing.append(run_name)
        mergeable_state = str(pr.get("mergeable_state") or "unknown")
        mergeable: bool | None
        if pr.get("mergeable") is None or mergeable_state == "unknown":
            mergeable = None
        else:
            mergeable = bool(pr["mergeable"]) and mergeable_state != "dirty"
        return MemberState(
            name=name, ref=ref, state=state, head=head, draft=bool(pr.get("draft")),
            approved_by=approved, changes_requested_by=changes, failing=tuple(failing),
            running=tuple(running), mergeable=mergeable,
            behind=mergeable_state == "behind", own_status=own,
        )  # fmt: skip

    def _check_runs(self, url: str) -> list[dict[str, Any]]:
        runs: list[dict[str, Any]] = []
        for page in range(1, 51):
            batch = (self._get(f"{url}?per_page=100&page={page}") or {}).get("check_runs") or []
            runs += batch
            if len(batch) < 100:
                break
        return runs

    def set_status(self, ref: Ref, sha: str, state: str, description: str,
                   target_url: str | None) -> None:  # fmt: skip
        body: dict[str, Any] = {"state": state, "description": description[:140],
                                "context": CONTEXT}  # fmt: skip
        if target_url:
            body["target_url"] = target_url
        self.request("POST", f"{GITHUB_API}/repos/{ref.repository}/statuses/{sha}", body)

    def upsert_comment(self, ref: Ref, markdown: str) -> bool:
        base = f"{GITHUB_API}/repos/{ref.repository}/issues"
        text = f"{MARKER}\n{markdown}"
        for comment in http.numbered_pages(self._get, f"{base}/{ref.number}/comments"):
            if _is_own_comment(comment.get("body")):
                if comment.get("body") == text:
                    return False
                self.request("PATCH", f"{base}/comments/{comment['id']}", {"body": text})
                return True
        self.request("POST", f"{base}/{ref.number}/comments", {"body": text})
        return True


_GITLAB_STATES = {"success": "success", "failure": "failed", "error": "failed",
                  "pending": "pending"}  # fmt: skip
_FROM_GITLAB = {"success": "success", "failed": "failure", "canceled": "failure",
                "pending": "pending", "running": "pending", "created": "pending"}  # fmt: skip


def _pipeline_blocker(pipeline: dict[str, Any], own: OwnStatus | None, jobs: bool) -> str | None:
    """The head pipeline's status as a blocker (``failure``, ``pending``) or None.

    GitLab adds an external status to the newest pipeline for its commit, so Forge's own
    pending or failed status makes the head pipeline running or failed by itself. The jobs
    (``jobs``: some other status was read on the commit) are read one by one, so the
    pipeline's overall status counts only when Forge's own status can't be why; otherwise
    the set would wait on itself for good. A failed pipeline with no jobs to read (a CI
    configuration error) still counts, unless it is an ``external`` one, which holds only
    statuses set through the API.
    """
    status = str(pipeline.get("status"))
    if status in ("success", "skipped", "manual"):
        return None
    if status == "failed" and own is not None and own.state == "failure":
        return None if jobs or pipeline.get("source") == "external" else "failure"
    if status in ("failed", "canceled"):
        return "failure"
    return None if own is not None and own.state == "pending" else "pending"


@dataclass
class GitLabProvider:
    """GitLab merge requests through ``forge.gitlab.Client`` (one client per project)."""

    client: Callable[[str], gitlab.Client]
    trusted_authors: tuple[str, ...] = ()  # empty: any author of a Forge status counts
    ignore: tuple[str, ...] = ()
    _clients: dict[str, gitlab.Client] = field(default_factory=dict)

    def _for(self, project: str) -> gitlab.Client:
        if project not in self._clients:
            self._clients[project] = self.client(project)
        return self._clients[project]

    def fetch(self, name: str, ref: Ref) -> MemberState:
        c = self._for(ref.repository)
        mr = c.request("GET", f"{c.project}/merge_requests/{ref.number}")
        head = str(mr["sha"])
        author = str((mr.get("author") or {}).get("username", ""))
        raw = str(mr.get("state"))
        state: PrState = "open" if raw == "opened" else "merged" if raw == "merged" else "closed"
        approvals = c.request("GET", f"{c.project}/merge_requests/{ref.number}/approvals") or {}
        approved = tuple(gitlab.approvers(approvals, author))
        failing: list[str] = []
        running: list[str] = []
        own: OwnStatus | None = None
        url = f"{c.project}/repository/commits/{head}/statuses"
        entries = http.numbered_pages(lambda page: c.request("GET", page), url)
        latest: dict[str, dict[str, Any]] = {}
        for entry in sorted(entries, key=lambda e: int(e.get("id", 0)), reverse=True):
            entry_name = str(entry.get("name", ""))
            if entry_name == CONTEXT:
                who = str((entry.get("author") or {}).get("username", ""))
                if own is None and (not self.trusted_authors or who in self.trusted_authors):
                    own = OwnStatus(_FROM_GITLAB.get(str(entry.get("status")), "pending"),
                                    str(entry.get("description") or ""))  # fmt: skip
                continue
            latest.setdefault(entry_name, entry)
        for entry_name, entry in sorted(latest.items()):
            if entry_name in self.ignore or entry.get("allow_failure"):
                continue
            if entry.get("status") == "skipped":  # never ran (e.g. `when: on_failure`)
                continue
            status = _FROM_GITLAB.get(str(entry.get("status")), "pending")
            if status == "failure":
                failing.append(entry_name)
            elif status == "pending":
                running.append(entry_name)
        pipeline = mr.get("head_pipeline") or {}
        if pipeline and str(pipeline.get("sha", head)) == head:
            blocker = _pipeline_blocker(pipeline, own, bool(latest))
            if blocker == "failure":
                failing.append("pipeline")
            elif blocker == "pending":
                running.append("pipeline")
        detail = str(mr.get("detailed_merge_status") or "")
        mergeable: bool | None
        if detail in ("checking", "unchecked", "preparing", "approvals_syncing"):
            mergeable = None
        else:
            mergeable = not (mr.get("has_conflicts") or detail in ("conflict", "broken_status"))
        return MemberState(
            name=name, ref=ref, state=state, head=head,
            draft=bool(mr.get("draft") or mr.get("work_in_progress")),
            approved_by=approved, failing=tuple(failing), running=tuple(running),
            mergeable=mergeable, behind=detail == "need_rebase", own_status=own,
        )  # fmt: skip

    def set_status(self, ref: Ref, sha: str, state: str, description: str,
                   target_url: str | None) -> None:  # fmt: skip
        c = self._for(ref.repository)
        body: dict[str, Any] = {"state": _GITLAB_STATES[state], "name": CONTEXT,
                                "description": description[:255]}  # fmt: skip
        if target_url:
            body["target_url"] = target_url
        c.request("POST", f"{c.project}/statuses/{sha}", body)

    def upsert_comment(self, ref: Ref, markdown: str) -> bool:
        c = self._for(ref.repository)
        base = f"{c.project}/merge_requests/{ref.number}/notes"
        text = f"{MARKER}\n{markdown}"
        notes = http.numbered_pages(lambda page: c.request("GET", page), f"{base}?sort=asc")
        for note in notes:
            if _is_own_comment(note.get("body")) and not note.get("system"):
                if note.get("body") == text:
                    return False
                c.request("PUT", f"{base}/{note['id']}", {"body": text})
                return True
        c.request("POST", base, {"body": text})
        return True


def gather(cs: Changeset, providers: dict[str, Provider]) -> list[MemberState]:
    """Read every member PR from its host."""
    states: list[MemberState] = []
    for result in cs.members:
        ref = ref_of(result.member)
        if ref.host not in providers:
            raise ValueError(f"{result.member.name}: no {ref.host} credentials configured")
        states.append(providers[ref.host].fetch(result.member.name, ref))
    return states


def apply(
    decision: Decision,
    states: list[MemberState],
    providers: dict[str, Provider],
    target_url: str | None = None,
    comment: bool = True,
) -> list[str]:
    """Set each open member's status and keep the comment on every member; returns what it
    changed. A status or comment that already says the same is left alone (idempotent)."""
    by_name = {s.name: s for s in states}
    text = markdown(decision)
    changed: list[str] = []
    for m in decision.members:
        s = by_name[m.name]
        host = providers[s.ref.host]
        if m.status is not None:
            current = s.own_status
            if current is None or (current.state, current.description) != (m.status, m.description):
                host.set_status(s.ref, s.head, m.status, m.description, target_url)
                changed.append(f"status {m.status} on {m.label} @ {_short(s.head)}")
        if comment and host.upsert_comment(s.ref, text):
            changed.append(f"comment on {m.label}")
    return changed
