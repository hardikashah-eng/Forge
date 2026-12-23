"""Paged lists past Forge's page limit: refuse a cut-short list instead of acting on it.

``http.numbered_pages`` reads at most 50 pages of 100. It used to stop there and return
the first 5,000 items as if they were all, so a caller looking for its own comment or a
reviewer's newest review past that point acted on a list that didn't have it.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from forge import cli, github, gitlab, http, linked_merge
from forge.linked_merge import Ref

GITLAB_API = "https://gitlab.example.com/api/v4"
HEAD = "abc1234"


def _pages(items: list[Any]) -> Any:
    """A list API: page ``n`` of 100 from ``items``, empty past the end."""

    def page_of(url: str) -> list[Any]:
        match = re.search(r"[?&]page=(\d+)", url)
        start = (int(match.group(1)) - 1) * 100 if match else 0
        return items[start : start + 100]

    return page_of


def _comments(n: int, marker: str) -> list[dict[str, Any]]:
    """``n`` comments from people, then Forge's own (its marker first) last."""
    people: list[dict[str, Any]] = [{"id": i, "body": f"note {i}"} for i in range(1, n + 1)]
    return [*people, {"id": n + 1, "body": f"{marker}\nscorecard"}]


# ---------- http.numbered_pages ----------


def test_a_list_of_exactly_the_limit_is_returned_whole() -> None:
    items = list(range(5000))
    assert http.numbered_pages(_pages(items), "https://h/x") == items


def test_one_item_past_the_limit_raises() -> None:
    with pytest.raises(ValueError, match="more than 5000 items"):
        http.numbered_pages(_pages(list(range(5001))), "https://h/x")


def test_a_smaller_limit_is_kept_and_checked() -> None:
    assert http.numbered_pages(_pages(list(range(200))), "https://h/x?a=1", limit=2) == list(
        range(200)
    )
    with pytest.raises(ValueError, match="more than 200 items"):
        http.numbered_pages(_pages(list(range(201))), "https://h/x?a=1", limit=2)


def test_a_short_page_is_the_last() -> None:
    urls: list[str] = []
    page_of = _pages(list(range(150)))

    def get(url: str) -> Any:
        urls.append(url)
        return page_of(url)

    assert http.numbered_pages(get, "https://h/x") == list(range(150))
    assert urls == ["https://h/x?per_page=100&page=1", "https://h/x?per_page=100&page=2"]


def test_the_error_is_a_value_error() -> None:
    """Callers that skip a comment on bad API data (``ValueError``) skip this one too."""
    assert issubclass(http.PageLimitError, ValueError)


# ---------- the callers ----------


def test_gitlab_post_does_not_duplicate_its_note_past_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = _comments(5050, gitlab.MARKER)
    calls: list[tuple[str, str, Any]] = []
    page_of = _pages(notes)

    def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        calls.append((method, url, body))
        if method == "GET" and "/notes" in url:
            return page_of(url)
        if method == "GET":
            return {"sha": HEAD, "author": {"username": "dev"}, "web_url": "https://gl/mr/5"}
        return {}

    monkeypatch.setenv("GITLAB_TOKEN", "t")
    monkeypatch.setenv("GITLAB_API_URL", GITLAB_API)
    monkeypatch.setattr(gitlab.Client, "request", request)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": "pass", "dimensions": []}))
    md = tmp_path / "card.md"
    md.write_text("scorecard")

    code = cli.main(["post-gitlab", "--project", "group/proj", "--mr", "5", "--sha", HEAD,
                     "--scorecard", str(card), "--markdown", str(md)])  # fmt: skip

    assert code == 0
    assert not [c for c in calls if c[0] in ("POST", "PUT") and "/notes" in c[1]]
    assert [c for c in calls if c[0] == "POST" and "/statuses/" in c[1]]  # the gate still lands
    assert "more than 5000 items" in capsys.readouterr().err


def test_linked_merge_comment_is_not_duplicated_past_the_limit() -> None:
    comments = _comments(5000, linked_merge.MARKER)
    writes: list[tuple[str, str]] = []
    page_of = _pages(comments)

    def request(method: str, url: str, body: Any) -> Any:
        if method != "GET":
            writes.append((method, url))
            return {}
        return page_of(url)

    provider = linked_merge.GitHubProvider(request)
    with pytest.raises(ValueError, match="more than 5000 items"):
        provider.upsert_comment(Ref("github", "org/api", 1), "table")
    assert writes == []  # neither a second comment nor an edit of someone else's


def test_linked_merge_does_not_miss_the_newest_review_past_the_limit() -> None:
    old = {"user": {"login": "rev"}, "state": "APPROVED", "commit_id": HEAD}
    filler = [{"user": {"login": "rev"}, "state": "COMMENTED"}] * 4999
    newest = {"user": {"login": "rev"}, "state": "CHANGES_REQUESTED", "commit_id": HEAD}
    reviews = _pages([old, *filler, newest])
    pr = {"head": {"sha": HEAD}, "user": {"login": "dev"}, "state": "open", "merged": False,
          "mergeable": True, "mergeable_state": "blocked"}  # fmt: skip

    def request(method: str, url: str, body: Any) -> Any:
        if "/reviews" in url:
            return reviews(url)
        if "/check-runs" in url:
            return {"check_runs": []}
        if "/statuses" in url:
            return []
        return pr

    provider = linked_merge.GitHubProvider(request)
    try:
        state = provider.fetch("api", Ref("github", "org/api", 1))
    except ValueError as exc:  # refusing is right: the list is incomplete
        assert "more than 5000 items" in str(exc)
        return
    assert "rev" not in state.approved_by  # what a cut-short list must never say


def test_github_reviews_past_the_limit_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    reviews = _pages([{"user": {"login": "rev"}, "state": "COMMENTED"}] * 5001)

    def request(token: str, method: str, url: str, body: Any = None) -> Any:
        return reviews(url)

    monkeypatch.setattr(github, "_request", request)
    with pytest.raises(ValueError, match="more than 5000 items"):
        github.reviews("t", "org/api", 1)
