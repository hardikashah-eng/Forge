"""``ci_history.fetch_github`` reads past GitHub's 1,000-run cap on filtered run listings.

The fake below behaves like the Actions runs endpoint as observed on a live repository: a
listing filtered by ``status`` (and, per GitHub's docs, by ``branch`` or ``event``) answers an
empty page with ``total_count`` 0 past its first 1,000 results, and ``created=<=T`` keeps runs
created at or before ``T``, newest first.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from forge import ci_history, cli, github

_START = datetime(2026, 12, 1, tzinfo=UTC)


def _runs(
    n: int, per_second: int = 1, failing: frozenset[int] = frozenset()
) -> list[dict[str, Any]]:
    """``n`` push runs on main, newest first, ``per_second`` of them created in each second."""
    out = []
    for i in range(n):
        created = _START - timedelta(seconds=i // per_second)
        out.append({"id": 10_000_000 - i, "head_sha": f"sha{i:05d}", "name": "CI",
                    "conclusion": "failure" if i in failing else "success",
                    "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ")})  # fmt: skip
    return out


class _FakeGitHub:
    def __init__(self, runs: list[dict[str, Any]]) -> None:
        self.runs = runs
        self.urls: list[str] = []

    def __call__(self, token: str, method: str, url: str) -> dict[str, Any]:
        self.urls.append(url)
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert method == "GET" and q["branch"] == "main" and q["event"] == "push"
        runs = self.runs
        if "created" in q:
            assert q["created"].startswith("<=")
            runs = [r for r in runs if r["created_at"] <= q["created"][2:]]
        per_page, page = int(q["per_page"]), int(q["page"])
        start = (page - 1) * per_page
        if start >= 1000:  # GitHub's cap on filtered listings
            return {"total_count": 0, "workflow_runs": []}
        return {"total_count": len(runs), "workflow_runs": runs[start : start + per_page]}


def _install(monkeypatch: pytest.MonkeyPatch, runs: list[dict[str, Any]]) -> _FakeGitHub:
    fake = _FakeGitHub(runs)
    monkeypatch.setattr(github, "_request", fake)
    return fake


def test_default_pages_read_past_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _runs(2500))
    got = ci_history.fetch_github("t", "o/r")  # default: 30 pages
    assert len(got) == 2500


def test_failure_older_than_the_cap_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _runs(1800, failing=frozenset({1500})))
    got = ci_history.fetch_github("t", "o/r")
    assert got["sha01500"] == "failure"
    assert sum(v == "failure" for v in got.values()) == 1


def test_runs_sharing_the_boundary_second_are_not_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    # 7 runs a second: the 1,000th run's second also holds runs 1,000..1,000+k
    runs = _runs(1400, per_second=7)
    _install(monkeypatch, runs)
    got = ci_history.fetch_github("t", "o/r")
    assert set(got) == {r["head_sha"] for r in runs}


def test_page_budget_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _install(monkeypatch, _runs(5000))
    got = ci_history.fetch_github("t", "o/r", pages=12)
    assert len(fake.urls) == 12
    assert len(got) == 1099  # page 11 is the empty one; page 12 repeats the 1,000th run


def test_short_history_sends_the_same_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _install(monkeypatch, _runs(250))
    assert len(ci_history.fetch_github("t", "o/r")) == 250
    assert len(fake.urls) == 3
    assert all("created" not in url for url in fake.urls)


def test_a_window_stuck_in_one_second_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _install(monkeypatch, _runs(1500, per_second=1500))
    got = ci_history.fetch_github("t", "o/r")
    assert len(got) == 1000  # can't page past one second's 1,000 runs; must not loop
    assert len(fake.urls) <= 30


def test_cli_writes_the_whole_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _install(monkeypatch, _runs(1300))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = tmp_path / "ci.jsonl"
    assert cli.main(["ci-history", "o/r", "--out", str(out)]) == 0
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1300
    assert "1300 commits" in capsys.readouterr().err
