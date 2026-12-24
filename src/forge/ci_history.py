"""CI results on the default branch, for the L4 "broke main" outcome label.

``fetch_github`` reads GitHub Actions runs triggered by pushes to a branch and reduces them
to one result per commit: ``failure`` if any run failed or timed out, else ``success`` if any
run succeeded (cancelled and skipped runs don't count). ``save`` and ``load`` keep that map as
JSON lines, so the outcome ledger stays offline and reproducible once the history is fetched.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from forge import github

_API = "https://api.github.com"
FAILED = {"failure", "timed_out"}
_CAP_PAGES = 10  # GitHub lists at most 1,000 runs (10 pages of 100) for a filtered query


def reduce_runs(runs: list[dict[str, Any]], workflow: str | None = None) -> dict[str, str]:
    """One result per commit from a list of workflow runs (optionally one workflow only)."""
    seen: dict[str, set[str]] = {}
    for run in runs:
        if workflow and run.get("name") != workflow:
            continue
        seen.setdefault(str(run.get("head_sha")), set()).add(str(run.get("conclusion")))
    out = {}
    for sha, conclusions in sorted(seen.items()):
        if conclusions & FAILED:
            out[sha] = "failure"
        elif "success" in conclusions:
            out[sha] = "success"
    return out


def fetch_github(token: str, repository: str, branch: str = "main", pages: int = 30,
                 workflow: str | None = None) -> dict[str, str]:  # fmt: skip
    """Push-triggered Actions runs on ``branch``, newest first, up to ``pages`` × 100."""
    runs: list[dict[str, Any]] = []
    for page in range(1, pages + 1):
        url = (f"{_API}/repos/{repository}/actions/runs?branch={branch}&event=push"
               f"&per_page=100&page={page}")  # fmt: skip
        batch = (github._request(token, "GET", url) or {}).get("workflow_runs") or []
        runs += batch
        if len(batch) < 100 or page == _CAP_PAGES:
            break
    if len(runs) == _CAP_PAGES * 100 and pages > _CAP_PAGES:
        runs += _older_runs(token, repository, branch, pages - _CAP_PAGES, runs)
    return reduce_runs(runs, workflow)


def _older_runs(token: str, repository: str, branch: str, pages: int,
                newer: list[dict[str, Any]]) -> list[dict[str, Any]]:  # fmt: skip
    """Runs older than ``newer``, read past GitHub's cap on filtered run listings.

    A listing filtered by branch or event returns at most 1,000 runs; past that GitHub
    answers an empty page. Each window here asks for runs created at or before the oldest one
    read so far (at or before, so runs in that same second aren't lost; repeats are dropped
    by run id), for up to ``pages`` pages in all. It stops at a short page, when the page
    budget runs out, or when a full window can't get past the second it started from."""
    seen = {run["id"] for run in newer if run.get("id") is not None}
    out: list[dict[str, Any]] = []
    oldest = _oldest(newer)
    while pages > 0 and oldest:
        window: list[dict[str, Any]] = []
        for page in range(1, min(pages, _CAP_PAGES) + 1):
            query = urlencode({"branch": branch, "event": "push", "created": f"<={oldest}",
                               "per_page": 100, "page": page})  # fmt: skip
            url = f"{_API}/repos/{repository}/actions/runs?{query}"
            batch = (github._request(token, "GET", url) or {}).get("workflow_runs") or []
            pages -= 1
            window += batch
            if len(batch) < 100:
                pages = 0
                break
        for run in window:
            if run.get("id") is None or run["id"] not in seen:
                seen.add(run.get("id"))
                out.append(run)
        start, oldest = oldest, _oldest(window)
        if oldest == start:
            break
    return out


def _oldest(runs: list[dict[str, Any]]) -> str:
    """The earliest ``created_at`` (GitHub's ISO-8601 UTC strings sort as times); "" if none."""
    return min((str(run["created_at"]) for run in runs if run.get("created_at")), default="")


def save(results: dict[str, str], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({"sha": sha, "ci": ci}) + "\n"
                            for sha, ci in sorted(results.items())), encoding="utf-8")  # fmt: skip


def load(path: Path) -> dict[str, str]:
    """The map ``save`` wrote; also accepts lines with ``conclusion`` in place of ``ci``."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            out[row["sha"]] = row.get("ci") or row.get("conclusion")
    return out
