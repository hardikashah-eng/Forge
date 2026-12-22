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
    return reduce_runs(runs, workflow)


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
