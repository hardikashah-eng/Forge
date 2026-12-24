"""Post the scorecard on the pull request as one comment that is updated on every push."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Collection
from typing import Any

from forge import http

MARKER = "<!-- forge-scorecard -->"
_API = "https://api.github.com"


def _request(token: str, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - fixed https host
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed https host
        raw = resp.read()
    return json.loads(raw) if raw else None


CHANGESET_MARKER = "<!-- forge-changeset -->"


def with_marker(markdown: str, marker: str = MARKER) -> str:
    return f"{marker}\n{markdown}"


def find_comment(comments: list[dict[str, Any]], marker: str = MARKER) -> int | None:
    """Return the id of Forge's existing comment with this marker, if there is one.

    Forge writes the marker as the comment's first line, so only a body that starts with
    it is Forge's: a reply that quotes or pastes the scorecard further down is someone
    else's comment, and editing it would overwrite their words.
    """
    for comment in comments:
        if str(comment.get("body") or "").lstrip().startswith(marker):
            return int(comment["id"])
    return None


# GitHub refuses an issue comment whose body is over 65,536 characters (422), which would
# leave the previous, stale scorecard up. Stay well under it: lengths are counted in UTF-16
# code units, never fewer than the characters GitHub counts, and the margin covers the rest.
GITHUB_COMMENT_LIMIT = 65_536
COMMENT_BUDGET = 60_000


def _length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _cut_note(count: int, unit: str) -> str:
    return (
        f"> **{count} more {unit}{'' if count == 1 else 's'} not shown:** GitHub limits a "
        f"comment to {GITHUB_COMMENT_LIMIT:,} characters. The full report is in the "
        "workflow run's log and job summary."
    )


def _is_separator_row(line: str) -> bool:
    """A Markdown table's ``|---|:--|`` row, which follows the header row."""
    stripped = line.strip()
    return "-" in stripped and "|" in stripped and not stripped.strip("|-: ")


def _item_lines(lines: list[str]) -> list[int]:
    """Indexes of table rows and list items outside code fences: the parts of a report
    that can go first without losing the verdict, headings or footer."""
    items: list[int] = []
    fenced = False
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            fenced = not fenced
        elif fenced or _is_separator_row(line):
            continue
        elif stripped.startswith("|"):
            if not (i + 1 < len(lines) and _is_separator_row(lines[i + 1])):  # header row
                items.append(i)
        elif stripped.startswith(("- ", "* ")):
            items.append(i)
    return items


def _cut_at_line(lines: list[str], budget: int) -> str:
    """Keep whole lines from the top while they fit in ``budget``; close an open code
    fence and any open ``<details>``, so the note shows."""
    room = budget - _length(_cut_note(len(lines), "line")) - len("\n```\n\n</details>\n") * 4
    kept: list[str] = []
    for line in lines:
        room -= _length(line) + 1
        if room < 0:
            break
        kept.append(line)
    fences = sum(1 for line in kept if line.lstrip().startswith(("```", "~~~")))
    tail = ["```"] if fences % 2 else []
    opened = sum(line.count("<details") - line.count("</details>") for line in kept)
    tail += ["", "</details>"] * min(max(opened, 0), 3)
    return "\n".join([*kept, *tail, "", _cut_note(len(lines) - len(kept), "line")])


def fit_comment(markdown: str, marker: str = MARKER, budget: int = COMMENT_BUDGET) -> str:
    """The comment body for ``markdown``: marker first, and no longer than ``budget``.

    A report that is too long loses table rows and list items from the bottom up (the
    verdict, headings and footer stay), with a note where the first one was cut. If that
    isn't enough, it is cut at a line, keeping the top. The marker line always stays, so
    the next update finds this comment.
    """
    body = with_marker(markdown, marker)
    if _length(body) <= budget:
        return body
    lines = body.split("\n")
    items = _item_lines(lines)
    over = _length(body) - budget + _length(_cut_note(len(items), "item")) + 3
    dropped: set[int] = set()
    for i in reversed(items):
        if over <= 0:
            break
        dropped.add(i)
        over -= _length(lines[i]) + 1
    if over > 0:
        return _cut_at_line(lines, budget)
    first = min(dropped)
    out: list[str] = []
    for i, line in enumerate(lines):
        if i == first:
            out += ["", _cut_note(len(dropped), "item"), ""]
        if i not in dropped:
            out.append(line)
    return "\n".join(out)


def upsert_pr_comment(
    token: str, repository: str, pr_number: int, markdown: str, marker: str = MARKER
) -> str:
    """Create or update the scorecard comment on ``owner/repo`` PR ``pr_number``.

    Returns the comment's URL.
    """
    base = f"{_API}/repos/{repository}/issues"
    comments: list[dict[str, Any]] = []
    page = 1
    while True:
        batch = _request(token, "GET", f"{base}/{pr_number}/comments?per_page=100&page={page}")
        comments += batch
        if len(batch) < 100:
            break
        page += 1
    body = {"body": fit_comment(markdown, marker)}
    existing = find_comment(comments, marker)
    if existing is None:
        created = _request(token, "POST", f"{base}/{pr_number}/comments", body)
        return str(created["html_url"])
    updated = _request(token, "PATCH", f"{base}/comments/{existing}", body)
    return str(updated["html_url"])


STATUS_CONTEXT = "Forge compliance gate"


def status_for(gate: str | None, fail_on: set[str]) -> tuple[str, str]:
    """The commit status (state, description) for a gate result.

    ``None`` means scoring didn't produce a verdict, which is an error, never a pass.
    """
    if gate is None:
        return "error", "Forge could not score this PR; see the run log"
    label = {"pass": "PASS", "review": "REVIEW: needs human review", "block": "BLOCK"}[gate]
    return ("failure" if gate in fail_on else "success"), f"Forge: {label}"


def set_status(
    token: str,
    repository: str,
    sha: str,
    state: str,
    description: str,
    target_url: str | None = None,
    context: str = STATUS_CONTEXT,
) -> None:
    """Set the gate's commit status on ``sha`` (the required check on protected branches)."""
    body: dict[str, Any] = {"state": state, "description": description[:140], "context": context}
    if target_url:
        body["target_url"] = target_url
    _request(token, "POST", f"{_API}/repos/{repository}/statuses/{sha}", body)


def _paged(token: str, url: str) -> list[Any]:
    return http.numbered_pages(lambda page: _request(token, "GET", page), url)


def reviews(token: str, repository: str, pr: int) -> list[dict[str, Any]]:
    """Every review on a PR, oldest first."""
    return _paged(token, f"{_API}/repos/{repository}/pulls/{pr}/reviews")


def dismiss_review(token: str, repository: str, pr: int, review_id: int, message: str) -> None:
    """Dismiss one review, so it no longer counts toward the PR's required approvals."""
    _request(token, "PUT", f"{_API}/repos/{repository}/pulls/{pr}/reviews/{review_id}/dismissals",
             {"message": message, "event": "DISMISS"})  # fmt: skip


def pr_author(token: str, repository: str, pr: int) -> str:
    data = _request(token, "GET", f"{_API}/repos/{repository}/pulls/{pr}")
    return str(data["user"]["login"])


def statuses(token: str, repository: str, sha: str) -> list[dict[str, Any]]:
    """Commit statuses on ``sha``, newest first."""
    return _paged(token, f"{_API}/repos/{repository}/commits/{sha}/statuses")


VERDICT_TAG = "verdict "


def review_description(fingerprint: str, decision_reason: str, approved: bool) -> str:
    """The status text for a REVIEW verdict; it names the verdict so an approval can be
    checked against it later."""
    head = f"Forge: REVIEW ({VERDICT_TAG}{fingerprint[:12]})"
    return f"{head} {'approved: ' if approved else ''}{decision_reason}"[:140]


# Who may have set the gate's status when nothing else is configured: GitHub Actions'
# own GITHUB_TOKEN. Policy (``review_approval.status_creators``) can name others.
DEFAULT_STATUS_CREATORS = ("github-actions[bot]",)


def current_review_verdict(
    entries: list[dict[str, Any]], creators: Collection[str] = DEFAULT_STATUS_CREATORS
) -> str | None:
    """The verdict fingerprint (12 characters) of the gate's newest status, if it is REVIEW
    and was set by one of ``creators`` (GitHub logins, compared case-insensitively); None
    otherwise. ``creators`` comes from the trusted target branch's policy, never the PR."""
    trusted = {login.casefold() for login in creators}
    for entry in entries:
        if entry.get("context") != STATUS_CONTEXT:
            continue
        creator = str((entry.get("creator") or {}).get("login", ""))
        description = str(entry.get("description") or "")
        if creator.casefold() not in trusted or not description.startswith("Forge: REVIEW ("):
            return None
        start = description.index(VERDICT_TAG) + len(VERDICT_TAG)
        return description[start : start + 12]
    return None


def pr_files(token: str, repository: str, pr: int) -> list[dict[str, Any]]:
    """The PR's changed files (filename, previous_filename, additions, deletions)."""
    return _paged(token, f"{_API}/repos/{repository}/pulls/{pr}/files")


def approve(token: str, repository: str, pr: int, sha: str, body: str) -> None:
    """Submit an approving review of exactly ``sha``."""
    _request(token, "POST", f"{_API}/repos/{repository}/pulls/{pr}/reviews",
             {"commit_id": sha, "event": "APPROVE", "body": body})  # fmt: skip
