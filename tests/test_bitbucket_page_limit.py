"""Bitbucket lists longer than Forge reads fail closed instead of being cut short."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import bitbucket, cli

_COMMENTS = f"{bitbucket.API}/repositories/ws/repo/pullrequests/42/comments"


class _PagedApi:
    """A faked Bitbucket API whose comment list has ``pages`` pages linked by ``next``."""

    def __init__(self, pages: int, forge_on: int | None = None) -> None:
        self.pages = pages
        self.forge_on = forge_on
        self.calls: list[tuple[str, str, Any]] = []

    def page_url(self, n: int) -> str:
        return f"{_COMMENTS}?pagelen=100" + ("" if n == 1 else f"&page={n}")

    def __call__(self, auth: str, method: str, url: str, body: Any = None) -> Any:
        self.calls.append((method, url, body))
        if method == "GET" and url.startswith(f"{_COMMENTS}?"):
            n = next(i for i in range(1, self.pages + 1) if self.page_url(i) == url)
            values: list[dict[str, Any]] = [
                {"id": n * 1000 + i, "content": {"raw": "lgtm"}} for i in range(100)
            ]
            if n == self.forge_on:
                values[-1] = {"id": 99, "content": {"raw": f"{bitbucket.MARKER}\nold"}}
            page: dict[str, Any] = {"values": values}
            if n < self.pages:
                page["next"] = self.page_url(n + 1)
            return page
        return {"links": {"html": {"href": "https://bitbucket.org/c/1"}}}

    def gets(self) -> int:
        return sum(1 for m, u, _ in self.calls if m == "GET" and u.startswith(_COMMENTS))

    def writes(self, method: str) -> list[str]:
        return [u for m, u, _ in self.calls if m == method and u.startswith(_COMMENTS)]


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, api: _PagedApi) -> int:
    monkeypatch.setenv("BITBUCKET_TOKEN", "t")
    monkeypatch.setattr(bitbucket, "_request", api)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": "block", "dimensions": []}))
    md = tmp_path / "card.md"
    md.write_text("scorecard")
    return cli.main(["post-bitbucket", "--repository", "ws/repo", "--pr", "42", "--sha",
                     "abc1234", "--scorecard", str(card), "--markdown", str(md)])  # fmt: skip


def _faked(monkeypatch: pytest.MonkeyPatch, pages: int) -> _PagedApi:
    api = _PagedApi(pages)
    monkeypatch.setattr(bitbucket, "_request", api)
    return api


def test_a_list_longer_than_the_limit_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _faked(monkeypatch, pages=51)
    with pytest.raises(bitbucket.PageLimitError, match="more than 50 pages"):
        bitbucket._paged("t", api.page_url(1))
    assert api.gets() == 50  # the next link is enough: no extra request to find out


def test_the_page_limit_error_is_a_value_error() -> None:
    assert issubclass(bitbucket.PageLimitError, ValueError)


def test_a_list_of_exactly_the_limit_is_read_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _faked(monkeypatch, pages=50)
    assert len(bitbucket._paged("t", api.page_url(1))) == 5000


def test_a_short_list_stops_at_its_last_page(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _faked(monkeypatch, pages=3)
    assert len(bitbucket._paged("t", api.page_url(1), limit=5)) == 300
    assert api.gets() == 3


def test_a_smaller_limit_applies(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _faked(monkeypatch, pages=3)
    with pytest.raises(bitbucket.PageLimitError, match="more than 2 pages"):
        bitbucket._paged("t", api.page_url(1), limit=2)


def test_a_cut_list_posts_no_duplicate_comment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = _PagedApi(pages=51, forge_on=51)  # Forge's comment is past the 50 pages read
    assert _run(tmp_path, monkeypatch, api) == 1
    assert api.writes("POST") == [] and api.writes("PUT") == []
    assert "could not comment" in capsys.readouterr().err
    status = next(b for m, u, b in api.calls if u.endswith("/statuses/build"))
    assert status["state"] == "FAILED"  # the gate's status is still set


def test_the_comment_on_the_last_page_read_is_updated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = _PagedApi(pages=50, forge_on=50)
    assert _run(tmp_path, monkeypatch, api) == 1
    assert api.writes("PUT") == [f"{_COMMENTS}/99"] and api.writes("POST") == []
