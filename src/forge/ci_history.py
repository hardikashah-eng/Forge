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
_CAP = 1000  # GitHub lists at most this many runs for a query filtered by branch or event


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
        # urlencode: a branch may hold ``&``, ``#``, ``+`` or a space, which would otherwise
        # change the query or make urllib reject the URL.
        query = urlencode({"branch": branch, "event": "push", "per_page": 100, "page": page})
        url = f"{_API}/repos/{repository}/actions/runs?{query}"
        batch = (github._request(token, "GET", url) or {}).get("workflow_runs") or []
        runs += batch
        if len(batch) < 100:
            break
    return reduce_runs(runs + _older_runs(token, repository, branch, pages, runs), workflow)


def _older_runs(token: str, repository: str, branch: str, pages: int,
                newer: list[dict[str, Any]]) -> list[dict[str, Any]]:  # fmt: skip
    """Runs older than ``newer``, when ``fetch_github``'s listing stopped at GitHub's cap.

    A listing filtered by branch or event returns at most 1,000 runs; past that GitHub answers
    an empty page, which ``fetch_github`` takes as the end. From there, each window asks for
    runs created at or before the oldest one read so far (at or before, so runs in that same
    second aren't lost; repeats are dropped by run id), within what's left of ``pages`` after
    the 11 pages already read. It stops at a short page, when the pages run out, or when a full
    window can't get past the second it started from."""
    oldest = _oldest(newer)
    if len(newer) != _CAP or not oldest:
        return []
    pages -= min(pages, _CAP // 100 + 1)
    seen = {run.get("id") for run in newer}
    out: list[dict[str, Any]] = []
    while pages > 0:
        window, short = _window(token, repository, branch, oldest, min(pages, _CAP // 100))
        pages = 0 if short else pages - _CAP // 100
        out += [run for run in window if run.get("id") not in seen]
        seen.update(run.get("id") for run in window)
        start, oldest = oldest, _oldest(window)
        if oldest == start:
            break
    return out


def _window(token: str, repository: str, branch: str, oldest: str,
            pages: int) -> tuple[list[dict[str, Any]], bool]:  # fmt: skip
    """Up to ``pages`` pages of push runs created at or before ``oldest``; True if one was short."""
    runs: list[dict[str, Any]] = []
    for page in range(1, pages + 1):
        query = urlencode({"branch": branch, "event": "push", "created": f"<={oldest}",
                           "per_page": 100, "page": page})  # fmt: skip
        batch = (github._request(token, "GET", f"{_API}/repos/{repository}/actions/runs?{query}")
                 or {}).get("workflow_runs") or []  # fmt: skip
        runs += batch
        if len(batch) < 100:
            return runs, True
    return runs, False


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
