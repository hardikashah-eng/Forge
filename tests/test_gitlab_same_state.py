"""GitLab refuses to set a commit status to the state it already has; a re-run still works.

GitLab's commit-status API answers 400 ("Cannot transition status via :enqueue from
:pending") when a pending status is posted again under the same name. ``forge
post-gitlab`` and ``forge linked-merge --post`` re-post on every run, so that answer
means "already set", not a failure. Every other error still is one.
"""

import io
import json
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest

from forge import cli, github, gitlab
from tests.test_linked_merge import A1, GL1, GL_API, FakeGitHub, FakeGitLab, _cs, _verdict

API = "https://gitlab.example.com/api/v4"
PROJECT = f"{API}/projects/group%2Fproj"
SAME = "Cannot transition status via :enqueue from :pending"


def _refusal(url: str, code: int, message: Any) -> HTTPError:
    raw = json.dumps({"message": message}).encode() if message is not None else b"not json"
    return HTTPError(url, code, "Bad Request", Message(), io.BytesIO(raw))


class StateMachine:
    """GitLab's rule for one status name: a pending status can't be set to pending again.
    A finished one (success, failed) is replaced by a new status, so it never refuses."""

    def __init__(self) -> None:
        self.active: dict[str, str] = {}  # name -> state of its pending status
        self.posted: list[dict[str, Any]] = []
        self.refused = 0

    def post(self, url: str, body: dict[str, Any]) -> None:
        if body["state"] == "pending" and self.active.get(body["name"]) == "pending":
            self.refused += 1
            raise _refusal(url, 400, f'{SAME} (Reason(s): Status cannot transition via "enqueue")')
        self.posted.append(body)
        if body["state"] == "pending":
            self.active[body["name"]] = "pending"
        else:
            self.active.pop(body["name"], None)


# ---------- forge post-gitlab ----------


def _post_gitlab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gl: StateMachine) -> int:
    monkeypatch.setenv("GITLAB_TOKEN", "t")
    monkeypatch.setenv("GITLAB_API_URL", API)

    def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        assert url.startswith(PROJECT)
        if method == "POST" and "/statuses/" in url:
            gl.post(url, body)
            return {}
        if method == "GET" and "/notes" in url:
            return []
        if method == "GET" and url.endswith("/approvals"):
            return {"approved_by": []}
        if method == "GET":
            return {"sha": "abc1234", "author": {"username": "dev"}, "web_url": "https://gl/mr/5"}
        return {}

    monkeypatch.setattr(gitlab.Client, "request", request)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": "review", "dimensions": []}))
    return cli.main(["post-gitlab", "--project", "group/proj", "--mr", "5", "--sha", "abc1234",
                     "--scorecard", str(card)])  # fmt: skip


def test_post_gitlab_rerun_while_review_waits_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gl = StateMachine()
    assert _post_gitlab(tmp_path, monkeypatch, gl) == 0
    assert gl.posted[-1]["state"] == "pending"
    assert _post_gitlab(tmp_path, monkeypatch, gl) == 0  # the pipeline is retried
    assert gl.refused == 1 and len(gl.posted) == 1
    assert "status pending" in capsys.readouterr().err


# ---------- gitlab.Client.set_status ----------


def _client(monkeypatch: pytest.MonkeyPatch, error: HTTPError | None) -> list[Any]:
    calls: list[Any] = []

    def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        calls.append((method, url, body))
        if error is not None:
            raise error
        return {}

    monkeypatch.setattr(gitlab.Client, "request", request)
    return calls


def test_set_status_counts_the_same_state_refusal_as_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _client(monkeypatch, _refusal(PROJECT, 400, SAME))
    gitlab.Client(API, "t", "group/proj").set_status("abc1234", "pending", "Forge: REVIEW")
    assert calls[0][2]["state"] == "pending" and calls[0][2]["name"] == gitlab.STATUS_NAME


def test_set_status_takes_a_status_name(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _client(monkeypatch, None)
    gitlab.Client(API, "t", "group/proj").set_status("abc1234", "failure", "x", "https://ci",
                                                     name="other")  # fmt: skip
    assert calls[0][2] == {"state": "failed", "name": "other", "description": "x",
                           "target_url": "https://ci"}  # fmt: skip


@pytest.mark.parametrize(
    ("state", "error"),
    [
        # A different state is already there (someone else's job is running it).
        ("pending", _refusal(PROJECT, 400, "Cannot transition status via :enqueue from :running")),
        # The same text for another state Forge sent.
        ("success", _refusal(PROJECT, 400, SAME)),
        ("pending", _refusal(PROJECT, 400, {"state": ["is invalid"]})),
        ("pending", _refusal(PROJECT, 400, None)),  # a body that isn't JSON
        ("pending", _refusal(PROJECT, 403, SAME)),
        ("pending", _refusal(PROJECT, 500, SAME)),
    ],
)
def test_set_status_raises_every_other_error(
    monkeypatch: pytest.MonkeyPatch, state: str, error: HTTPError
) -> None:
    _client(monkeypatch, error)
    with pytest.raises(HTTPError):
        gitlab.Client(API, "t", "group/proj").set_status("abc1234", state, "Forge")


# ---------- forge linked-merge --post ----------


class RefusingGitLab(FakeGitLab):
    def __init__(self) -> None:
        super().__init__()
        self.machine = StateMachine()

    def __call__(self, client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        if method == "POST" and "/statuses/" in url:
            self.machine.post(url, body)  # raises before the fake records it
        return super().__call__(client, method, url, body)


def test_linked_merge_rerun_with_a_new_pending_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeGitHub()
    monkeypatch.setenv("FORGE_GITHUB_TOKEN", "t")
    monkeypatch.setattr(github, "_request", gh)
    gl = RefusingGitLab()
    monkeypatch.setenv("GITLAB_TOKEN", "t")
    monkeypatch.setenv("GITLAB_API_URL", GL_API)

    def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        return gl(client, method, url, body)

    monkeypatch.setattr(gitlab.Client, "request", request)
    verdict = _verdict(tmp_path, _cs({"api": A1, "infra": GL1}, after={"api": ["infra"]}))

    gl.mr["head_pipeline"] = {"sha": GL1, "status": "running"}
    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert gl.statuses[-1]["status"] == "pending"

    # Still pending, for another reason: Forge re-posts pending with a new description.
    gl.mr["head_pipeline"] = {"sha": GL1, "status": "success"}
    gl.mr["detailed_merge_status"] = "checking"
    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert gl.machine.refused == 1
    # The GitHub member after it in the merge order is still updated.
    assert "mergeability not computed yet" in gh.own(A1)["description"]
