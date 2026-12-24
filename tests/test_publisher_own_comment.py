"""The scorecard publishers edit only Forge's own comment, never a reply that quotes it.

Forge writes its marker as the first line of the comment. A reviewer who quotes or pastes
the scorecard into their own comment carries the marker along further down; picking that
comment would overwrite their words (or fail with 403 where the token can't edit it).
"""

from typing import Any

import pytest

from forge import bitbucket, github, gitlab


def _quoting(marker: str) -> str:
    return f"Disagree with the Risk score:\n\n> {marker}\n> ## Forge · Compliance 90/100"


@pytest.mark.parametrize("marker", [github.MARKER, github.CHANGESET_MARKER])
def test_github_skips_comments_that_quote_the_scorecard(marker: str) -> None:
    comments: list[dict[str, Any]] = [
        {"id": 1, "body": _quoting(marker)},
        {"id": 2, "body": f"pasted raw:\n```\n{marker}\nscorecard\n```"},
        {"id": 3, "body": None},
        {"id": 7, "body": github.with_marker("## Forge · Compliance 90/100", marker)},
    ]
    assert github.find_comment(comments, marker) == 7
    assert github.find_comment(comments[:3], marker) is None


class _Bitbucket:
    def __init__(self, comments: list[dict[str, Any]]) -> None:
        self.comments = comments
        self.calls: list[tuple[str, str]] = []

    def __call__(self, auth: str, method: str, url: str, body: Any = None) -> Any:
        self.calls.append((method, url))
        return {"values": self.comments} if method == "GET" else {}


def _bb(comment_id: int, raw: str, **extra: Any) -> dict[str, Any]:
    return {"id": comment_id, "content": {"raw": raw}, **extra}


def test_bitbucket_updates_only_its_own_top_level_comment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    own = f"{bitbucket.MARKER}\nold scorecard"
    api = _Bitbucket([
        _bb(1, _quoting(bitbucket.MARKER)),
        _bb(2, own, parent={"id": 7}),  # a reply that pasted the scorecard whole
        _bb(3, own, inline={"path": "a.py", "to": 3}),
        _bb(4, own, deleted=True),
        _bb(7, own),
    ])  # fmt: skip
    monkeypatch.setattr(bitbucket, "_request", api)
    bitbucket.upsert_pr_comment("Bearer t", "ws/repo", 42, "new scorecard")
    writes = [(m, u) for m, u in api.calls if m != "GET"]
    assert writes == [("PUT", f"{bitbucket.API}/repositories/ws/repo/pullrequests/42/comments/7")]


def test_bitbucket_posts_a_new_comment_when_only_quotes_carry_the_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _Bitbucket([_bb(1, _quoting(bitbucket.MARKER))])
    monkeypatch.setattr(bitbucket, "_request", api)
    bitbucket.upsert_pr_comment("Bearer t", "ws/repo", 42, "new scorecard")
    assert [m for m, _ in api.calls if m != "GET"] == ["POST"]


API = "https://gitlab.example.com/api/v4"


class _GitLab:
    def __init__(self, notes: list[dict[str, Any]]) -> None:
        self.notes = notes
        self.calls: list[tuple[str, str]] = []

    def __call__(self, client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        self.calls.append((method, url))
        if method == "GET" and "/notes" in url:
            return self.notes if "page=1" in url else []
        return {"web_url": "https://gl/mr/5"} if method == "GET" else {}

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
            return self(client, method, url, body)

        monkeypatch.setattr(gitlab.Client, "request", request)


def test_gitlab_updates_its_own_note_not_a_reply_that_quotes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _GitLab([
        {"id": 3, "body": _quoting(gitlab.MARKER), "type": "DiscussionNote"},
        {"id": 4, "body": f"{gitlab.MARKER}\nold", "system": True},
        # Forge's own note, turned into a DiscussionNote by the reply above.
        {"id": 9, "body": f"{gitlab.MARKER}\nold", "type": "DiscussionNote"},
    ])  # fmt: skip
    fake.install(monkeypatch)
    gitlab.Client(API, "t", "group/proj").upsert_note(5, "new scorecard")
    writes = [(m, u.rsplit("/", 1)[-1]) for m, u in fake.calls if m != "GET"]
    assert writes == [("PUT", "9")]


def test_gitlab_posts_a_new_note_when_only_quotes_carry_the_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _GitLab([{"id": 3, "body": _quoting(gitlab.MARKER)}])
    fake.install(monkeypatch)
    gitlab.Client(API, "t", "group/proj").upsert_note(5, "new scorecard")
    assert [(m, u.rsplit("/", 1)[-1]) for m, u in fake.calls if m != "GET"] == [("POST", "notes")]
