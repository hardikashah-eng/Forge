"""Bitbucket Cloud: post the scorecard on the pull request and set the build status.

The same verdict as on GitHub: the scorecard is computed by ``forge score`` exactly the
same way; only where it is posted differs. Authentication, from the environment:

- ``BITBUCKET_TOKEN``: a repository or workspace access token (Bearer); or
- ``BITBUCKET_USERNAME`` and ``BITBUCKET_APP_PASSWORD`` (or an Atlassian API token).

Bitbucket renders no HTML in comments, so the scorecard's collapsible sections are turned
into plain Markdown headings, and the comment is found again by an invisible link marker.
"""

from __future__ import annotations

import base64
import os
import re
from datetime import datetime
from typing import Any

from forge import http

API = "https://api.bitbucket.org/2.0"
MARKER = "[//]: # (forge-scorecard)"
STATUS_KEY = "forge-compliance-gate"
STATUS_NAME = "Forge compliance gate"
_STATES = {"success": "SUCCESSFUL", "failure": "FAILED", "error": "FAILED",
           "pending": "INPROGRESS"}  # fmt: skip


class AuthError(RuntimeError):
    pass


def auth_header(env: dict[str, str] | None = None) -> str:
    env = dict(os.environ) if env is None else env
    if env.get("BITBUCKET_TOKEN"):
        return f"Bearer {env['BITBUCKET_TOKEN']}"
    user, secret = env.get("BITBUCKET_USERNAME"), env.get("BITBUCKET_APP_PASSWORD")
    if user and secret:
        return "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode()
    raise AuthError("set BITBUCKET_TOKEN, or BITBUCKET_USERNAME and BITBUCKET_APP_PASSWORD")


def _request(auth: str, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
    return http.request_json(method, url, API, {"Authorization": auth}, body,
                             "the Bitbucket API")  # fmt: skip


class PageLimitError(ValueError):
    """A Bitbucket list had more pages than Forge reads; don't act on the part that was read.

    A ``ValueError``, so ``forge post-bitbucket`` skips the comment with a message (as it
    does for other bad API data) and still sets the build status.
    """


def _paged(auth: str, url: str, limit: int = 50) -> list[dict[str, Any]]:
    """Every item of a Bitbucket list, following its ``next`` links for up to ``limit`` pages.

    If the last page read still has a ``next`` link, the list is longer than Forge reads:
    this raises ``PageLimitError`` rather than return the first ``limit`` pages, because a
    caller looking for its own comment would take a list cut short as one without it.
    """
    items: list[dict[str, Any]] = []
    next_url: str | None = url
    for _ in range(limit):
        if not next_url:
            return items
        page = _request(auth, "GET", next_url)
        items += page.get("values", [])
        next_url = page.get("next")
    if next_url:
        raise PageLimitError(
            f"{url} has more than {limit} pages ({len(items)} items read) and Forge reads "
            f"only the first {limit}, so it won't act on part of the list"
        )
    return items


def to_bitbucket_markdown(markdown: str) -> str:
    """Bitbucket shows HTML tags as text: turn the scorecard's into plain Markdown."""
    text = re.sub(r"<details><summary>(.*?)</summary>", r"**\1**", markdown)
    text = re.sub(r"</?(details|sub)>", "", text)
    return re.sub(r"<!--.*?-->\n?", "", text, flags=re.S)


def upsert_pr_comment(auth: str, repository: str, pr: int, markdown: str) -> str:
    """Create or update Forge's comment on ``workspace/repo`` PR ``pr``; returns its URL."""
    base = f"{API}/repositories/{repository}/pullrequests/{pr}/comments"
    body = {"content": {"raw": f"{MARKER}\n{to_bitbucket_markdown(markdown)}"}}
    for comment in _paged(auth, f"{base}?pagelen=100"):
        if MARKER in str((comment.get("content") or {}).get("raw", "")):
            updated = _request(auth, "PUT", f"{base}/{comment['id']}", body)
            return str(((updated or {}).get("links") or {}).get("html", {}).get("href", ""))
    created = _request(auth, "POST", base, body)
    return str(((created or {}).get("links") or {}).get("html", {}).get("href", ""))


def set_status(auth: str, repository: str, sha: str, state: str, description: str,
               url: str | None = None) -> None:  # fmt: skip
    """Set the gate's build status on ``sha`` (``state`` uses Forge's GitHub-style names)."""
    body: dict[str, Any] = {
        "key": STATUS_KEY,
        "name": STATUS_NAME,
        "state": _STATES[state],
        "description": description[:255],
        "url": url or f"https://bitbucket.org/{repository}/commits/{sha}",
    }
    _request(auth, "POST", f"{API}/repositories/{repository}/commit/{sha}/statuses/build", body)


def _when(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def approvals_since(pr: dict[str, Any], commit_date: str) -> list[str]:
    """Reviewers who approved after the head commit was made, excluding the author.

    Bitbucket doesn't tie an approval to a commit, so an approval only counts if it came
    after the head commit's date; turn on "reset approvals when the source branch is
    modified" in the repository settings as well.
    """
    author = ((pr.get("author") or {}).get("account_id")) or ""
    since = _when(commit_date)
    names: list[str] = []
    for p in pr.get("participants") or []:
        user = p.get("user") or {}
        if not p.get("approved") or user.get("account_id") == author:
            continue
        if user.get("type") == "app_user":  # bots and apps never count
            continue
        stamp = p.get("participated_on")
        if stamp and _when(str(stamp)) >= since:
            names.append(str(user.get("nickname") or user.get("display_name") or "?"))
    return sorted(names)


def review_status(auth: str, repository: str, pr: int, sha: str,
                  min_approvals: int = 1) -> tuple[str, str]:  # fmt: skip
    """A REVIEW verdict stays in progress until enough people approve after the head commit."""
    data = _request(auth, "GET", f"{API}/repositories/{repository}/pullrequests/{pr}")
    commit = _request(auth, "GET", f"{API}/repositories/{repository}/commit/{sha}")
    approvers = approvals_since(data, str(commit.get("date")))
    if len(approvers) >= min_approvals:
        return "success", f"Forge: REVIEW approved by {', '.join(approvers)}"
    need = min_approvals - len(approvers)
    return "pending", f"Forge: REVIEW needs {need} more approval(s) after {sha[:7]}"
