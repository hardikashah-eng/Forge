"""GitLab (gitlab.com or self-managed): post the scorecard on the merge request and set
the commit status.

The verdict is the one ``forge score`` computes everywhere; only where it is posted
differs. From the environment: ``GITLAB_TOKEN`` (a project or personal access token with
``api`` scope) and the API root, ``GITLAB_API_URL`` or GitLab CI's ``CI_API_V4_URL``
(default ``https://gitlab.com/api/v4``).
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from typing import Any
from urllib.error import HTTPError

from forge import http

MARKER = "<!-- forge-scorecard -->"
STATUS_NAME = "Forge compliance gate"
_STATES = {"success": "success", "failure": "failed", "error": "failed", "pending": "pending"}


def is_forge_note(note: dict[str, Any]) -> bool:
    """Forge's own scorecard note: not a system note, and starting with the marker, which
    Forge always writes first. A reply that quotes the scorecard keeps the marker further
    down, and is someone else's note. (A reply can't be told apart by its type: GitLab turns
    Forge's own note into a ``DiscussionNote`` once anyone replies to it.)"""
    if note.get("system"):
        return False
    return str(note.get("body") or "").lstrip().startswith(MARKER)


class AuthError(RuntimeError):
    """GitLab settings are missing or unsafe."""


def settings(env: dict[str, str] | None = None) -> tuple[str, str]:
    """(API root, token)."""
    env = dict(os.environ) if env is None else env
    token = env.get("GITLAB_TOKEN")
    if not token:
        raise AuthError("set GITLAB_TOKEN (a token with api scope)")
    api = env.get("GITLAB_API_URL") or env.get("CI_API_V4_URL") or "https://gitlab.com/api/v4"
    if not api.startswith("https://"):
        raise AuthError(f"the GitLab API must be https: {api}")
    return api.rstrip("/"), token


_TRANSITION = re.compile(r"Cannot transition status via :\w+ from :(\w+)")


def _already_in_state(exc: HTTPError, state: str) -> bool:
    """Whether GitLab refused a status because it already has ``state`` (GitLab's name)."""
    if exc.code != 400:
        return False
    try:
        message = str((json.loads(exc.read() or b"{}") or {}).get("message", ""))
    except (ValueError, OSError, AttributeError):
        return False
    found = _TRANSITION.search(message)
    return found is not None and found.group(1) == state


class Client:
    """One GitLab project, through its API root and token."""

    def __init__(self, api: str, token: str, project: str) -> None:
        self.api, self.token = api, token
        self.project = f"{api}/projects/{urllib.parse.quote(project, safe='')}"

    def request(self, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
        """Call the GitLab API (only URLs under the configured root)."""
        return http.request_json(method, url, self.api + "/", {"PRIVATE-TOKEN": self.token},
                                 body, "the configured GitLab API")  # fmt: skip

    def upsert_note(self, mr: int, markdown: str) -> str:
        """Create or update Forge's note on merge request ``mr``; returns the MR's URL."""
        base = f"{self.project}/merge_requests/{mr}/notes"
        body = {"body": f"{MARKER}\n{markdown}"}
        notes = http.numbered_pages(lambda page: self.request("GET", page), f"{base}?sort=asc")
        for note in notes:
            if is_forge_note(note):
                self.request("PUT", f"{base}/{note['id']}", body)
                break
        else:
            self.request("POST", base, body)
        return str(self.request("GET", f"{self.project}/merge_requests/{mr}").get("web_url", ""))

    def set_status(self, sha: str, state: str, description: str,
                   target_url: str | None = None, name: str = STATUS_NAME) -> None:  # fmt: skip
        """Set commit status ``name`` on ``sha``. GitLab refuses to set a status to the state
        it already has (a 400, "Cannot transition status via :enqueue from :pending"); that
        status already says what Forge wants, so the refusal counts as done. GitLab then
        keeps that status's earlier description. Every other error is raised."""
        body: dict[str, Any] = {"state": _STATES[state], "name": name,
                                "description": description[:255]}  # fmt: skip
        if target_url:
            body["target_url"] = target_url
        try:
            self.request("POST", f"{self.project}/statuses/{sha}", body)
        except HTTPError as exc:
            if not _already_in_state(exc, body["state"]):
                raise

    def review_status(self, mr: int, sha: str, min_approvals: int) -> tuple[str, str]:
        """A REVIEW verdict stays pending until enough people other than the author approve
        the merge request at the scored commit."""
        data = self.request("GET", f"{self.project}/merge_requests/{mr}")
        if str(data.get("sha", "")) != sha:
            return "pending", f"Forge: REVIEW scored {sha[:7]}, but the MR has moved on"
        approvals = self.request("GET", f"{self.project}/merge_requests/{mr}/approvals")
        names = approvers(approvals, str((data.get("author") or {}).get("username", "")))
        if len(names) >= min_approvals:
            return "success", f"Forge: REVIEW approved by {', '.join(names)}"
        need = min_approvals - len(names)
        return "pending", f"Forge: REVIEW needs {need} more approval(s) of {sha[:7]}"


# Bot users GitLab creates, by the usernames it gives them: project and group access tokens
# (``project_42_bot_<hex>``, or the older ``project_42_bot`` and ``project_42_bot1``)
# and service accounts (``service_account_<hex>``, ``service_account_group_9_<hex>``). The
# approvals API returns only basic user fields, with no bot flag, so the name is the signal.
_BOT_NAME = re.compile(r"(?:project|group)_\d+_bot(?:\d*|_[0-9a-z]+)|service_account_\w+",
                       re.IGNORECASE)  # fmt: skip


def is_bot(user: dict[str, Any]) -> bool:
    """Whether a GitLab user (as an API response gives it) is a bot, not a person."""
    name = str(user.get("username", ""))
    if user.get("bot") or name.lower().endswith("-bot"):  # GitLab's own bots: alert-bot, ...
        return True
    return bool(_BOT_NAME.fullmatch(name))


def approvers(approvals: dict[str, Any], author: str) -> list[str]:
    """People who approved, excluding the author and bot users."""
    names: list[str] = []
    for entry in approvals.get("approved_by") or []:
        user = entry.get("user") or {}
        name = str(user.get("username", ""))
        if name and name != author and not is_bot(user):
            names.append(name)
    return sorted(names)
