"""GitLab: the same verdict, posted as a merge-request note and a commit status."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, gitlab

API = "https://gitlab.example.com/api/v4"
PROJECT = f"{API}/projects/group%2Fproj"


class Fake:
    def __init__(self, notes: list[dict[str, Any]], mr: dict[str, Any],
                 approvals: dict[str, Any]) -> None:  # fmt: skip
        self.calls: list[tuple[str, str, Any]] = []
        self.notes, self.mr, self.approvals = notes, mr, approvals

    def __call__(self, client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        assert url.startswith(PROJECT)
        self.calls.append((method, url, body))
        if method == "GET" and "/notes" in url:
            return self.notes if "page=1" in url else []
        if method == "GET" and url.endswith("/approvals"):
            return self.approvals
        if method == "GET":
            return self.mr
        return {}

    def status(self) -> dict[str, Any]:
        body: dict[str, Any] = next(b for m, u, b in self.calls if "/statuses/" in u)
        return body


MR = {"sha": "abc1234", "author": {"username": "dev"}, "web_url": "https://gl/mr/5"}


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gate: str, fake: Fake) -> int:
    monkeypatch.setenv("GITLAB_TOKEN", "t")
    monkeypatch.setenv("GITLAB_API_URL", API)

    def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        return fake(client, method, url, body)

    monkeypatch.setattr(gitlab.Client, "request", request)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": gate, "dimensions": []}))
    md = tmp_path / "card.md"
    md.write_text("scorecard")
    return cli.main(["post-gitlab", "--project", "group/proj", "--mr", "5", "--sha", "abc1234",
                     "--scorecard", str(card), "--markdown", str(md)])  # fmt: skip


def test_pass_creates_a_note_and_a_success_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake([], MR, {})
    assert _run(tmp_path, monkeypatch, "pass", fake) == 0
    post = next(b for m, u, b in fake.calls if m == "POST" and u.endswith("/notes"))
    assert post["body"].startswith(gitlab.MARKER)
    assert fake.status() == {"state": "success", "name": "Forge compliance gate",
                             "description": "Forge: PASS"}  # fmt: skip


def test_existing_note_is_updated_and_block_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake([{"id": 9, "body": f"{gitlab.MARKER}\nold"}], MR, {})
    assert _run(tmp_path, monkeypatch, "block", fake) == 1
    assert any(m == "PUT" and u.endswith("/notes/9") for m, u, _ in fake.calls)
    assert fake.status()["state"] == "failed"


def test_review_needs_an_approval_from_someone_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    self_only = {"approved_by": [{"user": {"username": "dev"}},
                                 {"user": {"username": "ci-bot", "bot": True}}]}  # fmt: skip
    fake = Fake([], MR, self_only)
    assert _run(tmp_path, monkeypatch, "review", fake) == 0
    assert fake.status()["state"] == "pending"
    fake = Fake([], MR, {"approved_by": [{"user": {"username": "ann"}}]})
    _run(tmp_path, monkeypatch, "review", fake)
    assert fake.status()["state"] == "success" and "ann" in fake.status()["description"]
    moved = Fake([], {**MR, "sha": "def5678"}, {"approved_by": [{"user": {"username": "ann"}}]})
    _run(tmp_path, monkeypatch, "review", moved)
    assert moved.status()["state"] == "pending"  # the approval is for a newer commit


def test_settings_and_api_guard() -> None:
    assert gitlab.settings({"GITLAB_TOKEN": "t"}) == ("https://gitlab.com/api/v4", "t")
    assert gitlab.settings({"GITLAB_TOKEN": "t", "CI_API_V4_URL": API + "/"})[0] == API
    with pytest.raises(gitlab.AuthError):
        gitlab.settings({})
    with pytest.raises(gitlab.AuthError):
        gitlab.settings({"GITLAB_TOKEN": "t", "GITLAB_API_URL": "http://insecure/api/v4"})
    client = gitlab.Client(API, "t", "group/proj")
    with pytest.raises(ValueError, match="not the configured GitLab API"):
        client.request("GET", "https://elsewhere.example.com/api/v4/x")


def test_read_card_and_risk(tmp_path: Path) -> None:
    from forge import platform_post

    good = tmp_path / "c.json"
    good.write_text(json.dumps({"gate": "review", "dimensions": [{"id": "risk", "score": 31}]}))
    gate, card = platform_post.read_card(good)
    assert gate == "review" and platform_post.risk_of(card) == 31
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps({"gate": "maybe"}))
    assert platform_post.read_card(bad)[0] is None
    assert platform_post.read_card(tmp_path / "missing.json") == (None, {})
