"""Linked merge updates only Forge's own comment, never a reply that quotes or pastes it."""

from __future__ import annotations

from typing import Any, cast

from forge import linked_merge
from forge.linked_merge import MARKER, Ref

GH = Ref("github", "org/api", 7)
GL = Ref("gitlab", "grp/infra", 3)
GL_PROJECT = "https://gitlab.example.com/api/v4/projects/grp%2Finfra"


class FakeGitHub:
    """One PR's issue comments, oldest first; records every write."""

    def __init__(self, comments: list[dict[str, Any]]) -> None:
        self.comments = comments
        self.writes: list[tuple[str, str, Any]] = []

    def __call__(self, method: str, url: str, body: dict[str, Any] | None) -> Any:
        if method == "GET":
            assert url.split("?", 1)[0].endswith("/issues/7/comments")
            return self.comments if "page=1" in url else []
        self.writes.append((method, url.split("/repos/", 1)[1], body))
        return {}


class FakeGitLabClient:
    """One merge request's notes, oldest first; records every write."""

    project = GL_PROJECT

    def __init__(self, notes: list[dict[str, Any]]) -> None:
        self.notes = notes
        self.writes: list[tuple[str, str, Any]] = []

    def request(self, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
        if method == "GET":
            assert url.split("?", 1)[0].endswith("/merge_requests/3/notes")
            return self.notes if "page=1" in url else []
        self.writes.append((method, url.removeprefix(GL_PROJECT), body))
        return {}


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" for line in text.splitlines())


def _github(comments: list[dict[str, Any]]) -> tuple[linked_merge.GitHubProvider, FakeGitHub]:
    fake = FakeGitHub(comments)
    return linked_merge.GitHubProvider(fake), fake


def _gitlab(
    notes: list[dict[str, Any]],
) -> tuple[linked_merge.GitLabProvider, FakeGitLabClient]:
    fake = FakeGitLabClient(notes)
    return linked_merge.GitLabProvider(lambda project: cast(Any, fake)), fake


def test_github_a_reply_quoting_the_comment_is_left_alone() -> None:
    old = f"{MARKER}\nold set"
    provider, fake = _github(
        [{"id": 1, "body": f"Why is this held?\n\n{_quote(old)}"}, {"id": 2, "body": old}]
    )
    assert provider.upsert_comment(GH, "new set") is True
    assert fake.writes == [("PATCH", "org/api/issues/comments/2", {"body": f"{MARKER}\nnew set"})]


def test_github_a_pasted_marker_alone_is_not_forges_comment() -> None:
    provider, fake = _github([{"id": 1, "body": f"see below\n{MARKER}\nmy notes"}])
    assert provider.upsert_comment(GH, "new set") is True
    assert fake.writes == [("POST", "org/api/issues/7/comments", {"body": f"{MARKER}\nnew set"})]


def test_github_own_comment_unchanged_writes_nothing() -> None:
    provider, fake = _github(
        [{"id": 1, "body": f"> {MARKER}\n> same"}, {"id": 2, "body": f"{MARKER}\nsame"}]
    )
    assert provider.upsert_comment(GH, "same") is False
    assert fake.writes == []


def test_gitlab_a_reply_quoting_the_note_is_left_alone() -> None:
    old = f"{MARKER}\nold set"
    provider, fake = _gitlab(
        [
            {"id": 4, "body": f"{_quote(old)}\n\nWhy is this held?", "system": False},
            {"id": 5, "body": old, "system": False},
        ]
    )
    assert provider.upsert_comment(GL, "new set") is True
    assert fake.writes == [("PUT", "/merge_requests/3/notes/5", {"body": f"{MARKER}\nnew set"})]


def test_gitlab_a_pasted_marker_alone_is_not_forges_note() -> None:
    provider, fake = _gitlab([{"id": 4, "body": f"copy:\n{MARKER}\nmine", "system": False}])
    assert provider.upsert_comment(GL, "new set") is True
    assert fake.writes == [("POST", "/merge_requests/3/notes", {"body": f"{MARKER}\nnew set"})]


def test_gitlab_system_notes_are_still_skipped() -> None:
    provider, fake = _gitlab([{"id": 4, "body": f"{MARKER}\nold", "system": True}])
    assert provider.upsert_comment(GL, "new set") is True
    assert fake.writes == [("POST", "/merge_requests/3/notes", {"body": f"{MARKER}\nnew set"})]
