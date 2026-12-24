"""Branch and label values reach GitHub intact, whatever characters they hold."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from forge import ci_history, github, github_history

ODD = ["release/1.0", "fix a&b", "feat#12", "c++", "a%26b", "x=y"]


def _query(url: str) -> dict[str, list[str]]:
    parts = urlsplit(url)
    assert parts.fragment == ""  # a raw "#" would cut the query short
    assert " " not in url  # http.client rejects a request line with a space
    return parse_qs(parts.query, keep_blank_values=True)


@pytest.mark.parametrize("branch", ODD)
def test_ci_history_sends_the_branch_as_one_value(
    monkeypatch: pytest.MonkeyPatch, branch: str
) -> None:
    calls: list[str] = []

    def fake(token: str, method: str, url: str) -> dict[str, Any]:
        calls.append(url)
        return {"workflow_runs": []}

    monkeypatch.setattr(github, "_request", fake)
    ci_history.fetch_github("t", "o/r", branch=branch)
    query = _query(calls[0])
    assert query["branch"] == [branch]
    assert query["event"] == ["push"]
    assert query["per_page"] == ["100"] and query["page"] == ["1"]
    assert set(query) == {"branch", "event", "per_page", "page"}


@pytest.mark.parametrize("label", ODD + ["needs review"])
def test_issues_with_label_sends_the_label_as_one_value(
    monkeypatch: pytest.MonkeyPatch, label: str
) -> None:
    calls: list[str] = []

    def fake(token: str, method: str, url: str) -> list[dict[str, Any]]:
        calls.append(url)
        if url.endswith("page=1"):
            return [{"number": 1}, {"number": 2, "pull_request": {}}]
        return []

    monkeypatch.setattr(github, "_request", fake)
    found = github_history.issues_with_label("t", "o/r", label)
    assert [i["number"] for i in found] == [1]
    query = _query(calls[0])
    assert query["labels"] == [label]
    assert query["state"] == ["all"]
    assert query["page"] == ["1"]
    assert set(query) == {"state", "labels", "per_page", "page"}
