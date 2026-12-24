"""Read a GitHub branch's required status checks, for ``forge doctor``. Read-only.

Required checks come from two places: classic branch protection (shown on the branch) and
rulesets (``rules/branches``). Both are read with a token that can read the repository.
"""

from __future__ import annotations

import urllib.error
from typing import Any
from urllib.parse import quote

from forge import http

API = "https://api.github.com"


def _get(token: str, url: str) -> Any:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    return http.request_json("GET", url, API, headers, name="the GitHub API")


def classic_contexts(branch: dict[str, Any]) -> set[str]:
    """Required contexts in a ``GET /branches/{branch}`` answer."""
    required = (branch.get("protection") or {}).get("required_status_checks") or {}
    found = {str(c) for c in required.get("contexts") or []}
    return found | {str(c.get("context")) for c in required.get("checks") or [] if c}


def ruleset_contexts(rules: list[dict[str, Any]]) -> set[str]:
    """Required contexts in a ``GET /rules/branches/{branch}`` answer."""
    found: set[str] = set()
    for rule in rules or []:
        if rule.get("type") != "required_status_checks":
            continue
        for check in (rule.get("parameters") or {}).get("required_status_checks") or []:
            found.add(str(check.get("context")))
    return found


def required_contexts(token: str, repository: str, branch: str) -> tuple[set[str], str]:
    """The required status checks on ``branch``, and an error message ('' when read)."""
    base = f"{API}/repos/{repository}"
    name = quote(branch, safe="")
    try:
        found = classic_contexts(_get(token, f"{base}/branches/{name}") or {})
        found |= ruleset_contexts(_get(token, f"{base}/rules/branches/{name}") or [])
    except urllib.error.HTTPError as exc:
        return set(), f"HTTP {exc.code} from the GitHub API"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return set(), str(exc)
    return found, ""
