"""Bitbucket Cloud: the same verdict, posted as a PR comment and a build status."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import bitbucket, bypass, cli


def test_auth_from_the_environment() -> None:
    assert bitbucket.auth_header({"BITBUCKET_TOKEN": "t"}) == "Bearer t"
    basic = bitbucket.auth_header({"BITBUCKET_USERNAME": "u", "BITBUCKET_APP_PASSWORD": "p"})
    assert basic == "Basic dTpw"
    with pytest.raises(bitbucket.AuthError):
        bitbucket.auth_header({})


def test_markdown_without_html() -> None:
    text = "<!-- m -->\n<details><summary>Risk: why</summary>\n\nbody\n</details>\n<sub>x</sub>"
    out = bitbucket.to_bitbucket_markdown(text)
    assert out == "**Risk: why**\n\nbody\n\nx"


def test_only_approvals_after_the_head_commit_count() -> None:
    pr = {
        "author": {"account_id": "dev"},
        "participants": [
            {"user": {"account_id": "a", "nickname": "ann"}, "approved": True,
             "participated_on": "2026-12-18T10:00:00+00:00"},
            {"user": {"account_id": "b", "nickname": "bo"}, "approved": True,
             "participated_on": "2026-12-17T10:00:00+00:00"},  # before the push
            {"user": {"account_id": "dev", "nickname": "dev"}, "approved": True,
             "participated_on": "2026-12-18T11:00:00+00:00"},  # the author
            {"user": {"account_id": "c", "nickname": "bot", "type": "app_user"},
             "approved": True, "participated_on": "2026-12-18T11:00:00+00:00"},
            {"user": {"account_id": "d", "nickname": "dee"}, "approved": False,
             "participated_on": "2026-12-18T11:00:00+00:00"},
        ],
    }  # fmt: skip
    assert bitbucket.approvals_since(pr, "2026-12-18T09:00:00Z") == ["ann"]


class _Api:
    def __init__(self, comments: list[dict[str, Any]], pr: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.comments = comments
        self.pr = pr or {"author": {"account_id": "dev"}, "participants": []}

    def __call__(self, auth: str, method: str, url: str, body: Any = None) -> Any:
        self.calls.append((method, url, body))
        if method == "GET" and "/comments" in url:
            return {"values": self.comments}
        if method == "GET" and url.endswith("/pullrequests/42"):
            return self.pr
        if method == "GET" and "/commit/" in url:
            return {"date": "2026-12-18T09:00:00+00:00"}
        return {"links": {"html": {"href": "https://bitbucket.org/c/1"}}}


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gate: str, api: _Api) -> int:
    monkeypatch.setenv("BITBUCKET_TOKEN", "t")
    monkeypatch.setattr(bitbucket, "_request", api)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": gate, "dimensions": []}))
    md = tmp_path / "card.md"
    md.write_text("<details><summary>S</summary>x</details>")
    return cli.main(["post-bitbucket", "--repository", "ws/repo", "--pr", "42", "--sha",
                     "abc1234", "--scorecard", str(card), "--markdown", str(md)])  # fmt: skip


def _status(api: _Api) -> dict[str, Any]:
    body: dict[str, Any] = next(b for m, u, b in api.calls if u.endswith("/statuses/build"))
    return body


def test_pass_posts_comment_and_successful_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = _Api([])
    assert _run(tmp_path, monkeypatch, "pass", api) == 0
    post = next(b for m, u, b in api.calls if m == "POST" and u.endswith("/comments"))
    assert post["content"]["raw"].startswith(bitbucket.MARKER) and "**S**" in post["content"]["raw"]
    status = _status(api)
    assert status["state"] == "SUCCESSFUL" and status["key"] == "forge-compliance-gate"


def test_existing_comment_is_updated_and_block_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = _Api([{"id": 7, "content": {"raw": f"{bitbucket.MARKER}\nold"}}])
    assert _run(tmp_path, monkeypatch, "block", api) == 1
    assert any(m == "PUT" and u.endswith("/comments/7") for m, u, _ in api.calls)
    assert _status(api)["state"] == "FAILED"


def test_review_waits_for_an_approval_after_the_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = _Api([])
    assert _run(tmp_path, monkeypatch, "review", api) == 0
    assert _status(api)["state"] == "INPROGRESS"
    approved = {"author": {"account_id": "dev"}, "source": {"commit": {"hash": "abc1234"}},
                "participants": [
        {"user": {"account_id": "a", "nickname": "ann"}, "approved": True,
         "participated_on": "2026-12-18T10:00:00+00:00"}]}  # fmt: skip
    api = _Api([], approved)
    _run(tmp_path, monkeypatch, "review", api)
    assert _status(api)["state"] == "SUCCESSFUL"
    assert "ann" in _status(api)["description"]


def test_requests_only_go_to_the_bitbucket_api() -> None:
    with pytest.raises(ValueError, match="not the Bitbucket API"):
        bitbucket._request("Bearer t", "GET", "https://example.com/x")


def test_bitbucket_pipelines_is_ci_config(tmp_path: Path) -> None:
    base, head = tmp_path / "b", tmp_path / "h"
    base.mkdir()
    head.mkdir()
    (base / "bitbucket-pipelines.yml").write_text("steps:\n  - script:\n      - pytest\n")
    (head / "bitbucket-pipelines.yml").write_text("steps:\n  - script:\n      - echo hi\n")
    found = bypass.detect(base, head, ["bitbucket-pipelines.yml"], [])
    assert [f.code for f in found] == ["ci-test-removed"]
