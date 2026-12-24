"""A merged-PR limit below 1 is refused, not sliced into a short, arbitrary list."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from forge import cli, github, github_history, outcomes, review_history


def _fake_github(monkeypatch: pytest.MonkeyPatch, pages: int = 3) -> list[str]:
    """``pages`` full pages of merged PRs, numbered from 0; returns the URLs requested."""
    calls: list[str] = []

    def request(token: str, method: str, url: str, body: Any = None) -> Any:
        calls.append(url)
        page = int(url.rsplit("page=", 1)[1])
        if "/pulls?" not in url or page > pages:
            return []
        first = (page - 1) * 100
        return [
            {"number": n, "merged_at": "2026-01-01T00:00:00Z"} for n in range(first, first + 100)
        ]

    monkeypatch.setattr(github, "_request", request)
    return calls


@pytest.mark.parametrize("limit", [0, -1, -5, -100])
def test_a_limit_below_one_is_refused_before_any_request(
    monkeypatch: pytest.MonkeyPatch, limit: int
) -> None:
    calls = _fake_github(monkeypatch)
    with pytest.raises(ValueError, match="at least 1"):
        github_history.merged_prs("t", "o/r", limit)
    assert calls == []


@pytest.mark.parametrize(
    ("limit", "count", "requests"), [(1, 1, 1), (100, 100, 1), (150, 150, 2), (1000, 300, 4)]
)
def test_a_positive_limit_still_reads_the_newest_prs(
    monkeypatch: pytest.MonkeyPatch, limit: int, count: int, requests: int
) -> None:
    calls = _fake_github(monkeypatch)
    prs = github_history.merged_prs("t", "o/r", limit)
    assert [p["number"] for p in prs] == list(range(count))
    assert len(calls) == requests


def test_review_history_fetch_refuses_a_negative_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_github(monkeypatch)
    with pytest.raises(ValueError, match="at least 1"):
        review_history.fetch_github("t", "o/r", -1)
    assert calls == []


def test_review_history_command_writes_no_short_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _fake_github(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = tmp_path / "reviews.jsonl"
    with pytest.raises(ValueError, match="at least 1"):
        cli.main(["review-history", "o/r", "--limit", "-1", "--out", str(out)])
    assert calls == [] and not out.exists()


def test_shadow_report_refuses_a_negative_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _fake_github(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setattr(outcomes, "label", lambda repo, **kwargs: [])
    with pytest.raises(ValueError, match="at least 1"):
        cli.main(["shadow-report", str(tmp_path), "--repository", "o/r", "--limit", "-1"])
    assert calls == []
