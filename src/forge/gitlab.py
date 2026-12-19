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
import urllib.parse
import urllib.request
from typing import Any

MARKER = "<!-- forge-scorecard -->"
STATUS_NAME = "Forge compliance gate"
_STATES = {"success": "success", "failure": "failed", "error": "failed", "pending": "pending"}


class AuthError(RuntimeError):
    pass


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


class Client:
    def __init__(self, api: str, token: str, project: str) -> None:
        self.api, self.token = api, token
        self.project = f"{api}/projects/{urllib.parse.quote(project, safe='')}"

    def request(self, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
        if not url.startswith(self.api + "/"):
            raise ValueError(f"refusing to call {url}: not the configured GitLab API")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - https only
        req.add_header("PRIVATE-TOKEN", self.token)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - https only
            raw = resp.read()
        return json.loads(raw) if raw else None

    def _pages(self, url: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, 51):
            batch = self.request(
                "GET", f"{url}{'&' if '?' in url else '?'}per_page=100&page={page}"
            )
            if not batch:
                break
            items += batch
        return items

    def upsert_note(self, mr: int, markdown: str) -> str:
        """Create or update Forge's note on merge request ``mr``; returns the MR's URL."""
        base = f"{self.project}/merge_requests/{mr}/notes"
        body = {"body": f"{MARKER}\n{markdown}"}
        for note in self._pages(f"{base}?sort=asc"):
            if MARKER in str(note.get("body", "")) and not note.get("system"):
                self.request("PUT", f"{base}/{note['id']}", body)
                break
        else:
            self.request("POST", base, body)
        return str(self.request("GET", f"{self.project}/merge_requests/{mr}").get("web_url", ""))

    def set_status(self, sha: str, state: str, description: str,
                   target_url: str | None = None) -> None:  # fmt: skip
        body: dict[str, Any] = {"state": _STATES[state], "name": STATUS_NAME,
                                "description": description[:255]}  # fmt: skip
        if target_url:
            body["target_url"] = target_url
        self.request("POST", f"{self.project}/statuses/{sha}", body)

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


def approvers(approvals: dict[str, Any], author: str) -> list[str]:
    """People who approved, excluding the author and bot users."""
    names: list[str] = []
    for entry in approvals.get("approved_by") or []:
        user = entry.get("user") or {}
        name = str(user.get("username", ""))
        if name and name != author and not user.get("bot") and not name.endswith("-bot"):
            names.append(name)
    return sorted(names)
