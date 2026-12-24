"""Read-only GitHub history for reports: merged PRs, their comments, labelled issues."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from forge import github

_API = "https://api.github.com"


def merged_prs(token: str, repository: str, limit: int) -> list[dict[str, Any]]:
    """The ``limit`` most recently updated merged PRs, newest first.

    ``limit`` must be at least 1. Below that, slicing would quietly return the first page
    minus its last ``-limit`` PRs (or nothing), so ``--limit -1`` read as "no limit" would
    grade or save a short, arbitrary list. Refused before any request is made.
    """
    if limit < 1:
        raise ValueError(f"merged PRs: limit must be at least 1, got {limit}")
    out: list[dict[str, Any]] = []
    for page in range(1, 51):
        query = f"state=closed&sort=updated&direction=desc&per_page=100&page={page}"
        batch = github._request(token, "GET", f"{_API}/repos/{repository}/pulls?{query}")
        out += [pr for pr in batch or [] if pr.get("merged_at")]
        if not batch or len(out) >= limit:
            break
    return out[:limit]


def pr_comments(token: str, repository: str, pr: int) -> list[dict[str, Any]]:
    """Every conversation comment on a PR, oldest first."""
    return github._paged(token, f"{_API}/repos/{repository}/issues/{pr}/comments")


def issues_with_label(token: str, repository: str, label: str) -> list[dict[str, Any]]:
    """Every issue (open or closed, not PRs) with ``label``."""
    query = urlencode({"state": "all", "labels": label})  # a label may hold spaces, & or #
    found = github._paged(token, f"{_API}/repos/{repository}/issues?{query}")
    return [i for i in found if "pull_request" not in i]
