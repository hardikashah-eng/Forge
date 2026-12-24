"""GitLab bot users don't count as approvers.

GitLab's approvals API gives each approver's basic fields only (id, username, name, state,
avatar and web URLs), never a bot flag, so access-token bots and service accounts must be
told apart by the usernames GitLab gives them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, gitlab, linked_merge
from forge.linked_merge import Ref

API = "https://gitlab.example.com/api/v4"
PROJECT = f"{API}/projects/group%2Fproj"
SHA = "abc1234"


def _user(username: str) -> dict[str, Any]:
    """An approver as GitLab's approvals API returns it: no ``bot`` field."""
    return {"id": 7, "username": username, "name": username, "state": "active",
            "avatar_url": None, "web_url": f"https://gitlab.example.com/{username}"}  # fmt: skip


def _approved(*usernames: str) -> dict[str, Any]:
    return {"approved_by": [{"user": _user(name)} for name in usernames]}


BOTS = [
    "project_42_bot_abc123",  # project access token
    "project_42_bot",  # older project access token
    "project_42_bot3",  # older, numbered
    "group_9_bot_def456",  # group access token
    "service_account_aa11",  # instance service account
    "service_account_group_9_aa11",  # group service account
    "GitLab-Admin-Bot",  # GitLab's own bot, capitalised
]
PEOPLE = ["ann", "project_lead", "bot_fan", "project_42_botany", "service_accountant"]


@pytest.mark.parametrize("username", BOTS)
def test_bot_usernames_are_bots(username: str) -> None:
    assert gitlab.is_bot(_user(username))


@pytest.mark.parametrize("username", PEOPLE)
def test_people_are_not_bots(username: str) -> None:
    assert not gitlab.is_bot(_user(username))


def test_explicit_bot_flag_and_old_suffix_still_count() -> None:
    assert gitlab.is_bot({"username": "ci", "bot": True})
    assert gitlab.is_bot({"username": "alert-bot"})


@pytest.mark.parametrize("username", BOTS)
def test_a_bot_approval_is_not_counted(username: str) -> None:
    assert gitlab.approvers(_approved(username, "ann"), "dev") == ["ann"]


def _post_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, approvals: dict[str, Any]
                 ) -> dict[str, Any]:  # fmt: skip
    """Run ``forge post-gitlab`` on a REVIEW verdict; return the commit status it set."""
    calls: list[tuple[str, str, Any]] = []
    mr = {"sha": SHA, "author": {"username": "dev"}, "web_url": "https://gl/mr/5"}

    def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        assert url.startswith(PROJECT)
        calls.append((method, url, body))
        if method == "GET" and "/notes" in url:
            return []
        if method == "GET" and url.endswith("/approvals"):
            return approvals
        return mr if method == "GET" else {}

    monkeypatch.setenv("GITLAB_TOKEN", "t")
    monkeypatch.setenv("GITLAB_API_URL", API)
    monkeypatch.setattr(gitlab.Client, "request", request)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": "review", "dimensions": []}))
    md = tmp_path / "card.md"
    md.write_text("scorecard")
    cli.main(["post-gitlab", "--project", "group/proj", "--mr", "5", "--sha", SHA,
              "--scorecard", str(card), "--markdown", str(md)])  # fmt: skip
    status: dict[str, Any] = next(b for m, u, b in calls if "/statuses/" in u)
    return status


def test_post_gitlab_review_stays_pending_on_an_access_token_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status = _post_review(tmp_path, monkeypatch, _approved("project_42_bot_abc123"))
    assert status["state"] == "pending"
    assert "needs 1 more approval" in status["description"]


def test_post_gitlab_review_passes_on_a_person_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status = _post_review(tmp_path, monkeypatch, _approved("service_account_bb22", "ann"))
    assert status["state"] == "success"
    assert status["description"] == "Forge: REVIEW approved by ann"


def test_linked_merge_ignores_bot_approvals(monkeypatch: pytest.MonkeyPatch) -> None:
    mr = {"sha": SHA, "state": "opened", "author": {"username": "dev"},
          "detailed_merge_status": "mergeable", "has_conflicts": False}  # fmt: skip

    def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        if url.endswith("/approvals"):
            return _approved("group_9_bot_def456", "ann")
        if "/statuses" in url:
            return []
        return mr

    monkeypatch.setattr(gitlab.Client, "request", request)
    provider = linked_merge.GitLabProvider(lambda project: gitlab.Client(API, "t", project))
    state = provider.fetch("infra", Ref("gitlab", "group/proj", 5))
    assert state.approved_by == ("ann",)
