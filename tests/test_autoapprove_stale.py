"""Auto-approval: Forge withdraws its own approval once the PR's current commit doesn't qualify.

GitHub keeps counting an approval of an earlier commit unless branch protection dismisses
stale approvals (off by default), so a PR approved while it was low risk stayed approved
after a push that touches protected paths, fails the gate or grows past the limits.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import pytest

from forge import autoapprove, github
from forge.policy import AutoApprovePolicy

AGENT = {"agent": "coder", "allowed": True}
BOT = {"login": "github-actions[bot]", "type": "Bot"}
SAFE = [{"filename": "src/ui/button.py", "additions": 3, "deletions": 1}]
WORKFLOW = [*SAFE, {"filename": ".github/workflows/release.yml", "additions": 4, "deletions": 0}]


def _forge_approval(review_id: int, sha: str, **extra: Any) -> dict[str, Any]:
    body = f"{autoapprove.REVIEW_MARKER}\nForge auto-approval: every gate passed."
    return {"id": review_id, "user": BOT, "commit_id": sha, "state": "APPROVED", "body": body,
            **extra}  # fmt: skip


class FakeGitHub:
    def __init__(self, reviews: list[dict[str, Any]], files: list[dict[str, Any]]) -> None:
        self.reviews = reviews
        self.files = files
        self.approved: list[str] = []
        self.dismissed: list[tuple[int, str]] = []
        self.fail_dismiss = False

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
        monkeypatch.setattr(github, "pr_files", lambda *a: self.files)
        monkeypatch.setattr(github, "reviews", lambda *a: self.reviews)
        monkeypatch.setattr(github, "approve", self._approve)
        monkeypatch.setattr(github, "dismiss_review", self._dismiss, raising=False)
        return self

    def _approve(self, token: str, repo: str, pr: int, sha: str, body: str) -> None:
        self.approved.append(sha)

    def _dismiss(self, token: str, repo: str, pr: int, review_id: int, message: str) -> None:
        if self.fail_dismiss:
            raise OSError("403 Forbidden")
        self.dismissed.append((review_id, message))


def _trusted(tmp_path: Path) -> Path:
    (tmp_path / ".forge").mkdir()
    (tmp_path / ".forge" / "risk-profile.yaml").write_text("default: 0.2\n", encoding="utf-8")
    return tmp_path


Mode = Literal["off", "dry_run", "approve"]


def _run(root: Path, sha: str, gate: str = "pass", mode: Mode = "approve") -> tuple[str, bool]:
    policy = AutoApprovePolicy(mode=mode)
    note, decision = autoapprove.for_pr("t", "o/r", 7, sha, gate, policy, root, AGENT, "Bot")
    return note, decision.qualifies


def test_a_push_to_protected_paths_withdraws_the_earlier_approval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGitHub([_forge_approval(11, "aaa1111")], WORKFLOW).install(monkeypatch)
    note, qualifies = _run(_trusted(tmp_path), "bbb2222")
    assert not qualifies and fake.approved == []
    assert [review_id for review_id, _ in fake.dismissed] == [11]
    assert "bbb2222" in fake.dismissed[0][1]
    assert "withdrew its earlier approval of `aaa1111`" in note


@pytest.mark.parametrize("gate", ["review", "block", None])
def test_a_gate_that_stops_passing_withdraws_the_approval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, gate: str | None
) -> None:
    fake = FakeGitHub([_forge_approval(11, "aaa1111")], SAFE).install(monkeypatch)
    policy = AutoApprovePolicy(mode="approve")
    _, decision = autoapprove.for_pr("t", "o/r", 7, "bbb2222", gate, policy, _trusted(tmp_path),
                                     AGENT, "Bot")  # fmt: skip
    assert not decision.qualifies and [i for i, _ in fake.dismissed] == [11]


def test_an_approval_of_this_very_commit_is_withdrawn_when_it_stops_qualifying(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGitHub([_forge_approval(11, "aaa1111")], SAFE).install(monkeypatch)
    _run(_trusted(tmp_path), "aaa1111", gate="review")  # rerun: same commit, now REVIEW
    assert [i for i, _ in fake.dismissed] == [11]


def test_dry_run_withdraws_approvals_left_from_approve_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGitHub([_forge_approval(11, "aaa1111")], SAFE).install(monkeypatch)
    note, qualifies = _run(_trusted(tmp_path), "bbb2222", mode="dry_run")
    assert qualifies and fake.approved == [] and [i for i, _ in fake.dismissed] == [11]
    assert "would approve" in note


def test_a_qualifying_commit_keeps_and_renews_the_approval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGitHub([_forge_approval(11, "aaa1111")], SAFE).install(monkeypatch)
    _, qualifies = _run(_trusted(tmp_path), "bbb2222")
    assert qualifies and fake.approved == ["bbb2222"] and fake.dismissed == []


def test_people_other_bots_and_settled_reviews_are_never_dismissed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    person = {"login": "dana", "type": "User"}
    quoted = _forge_approval(1, "aaa1111", user=person)  # a person pasted the marker
    other_bot = {"id": 2, "user": BOT, "commit_id": "aaa1111", "state": "APPROVED",
                 "body": "LGTM, dependency bump"}  # fmt: skip
    already = _forge_approval(3, "aaa1111", state="DISMISSED")
    comment = _forge_approval(4, "aaa1111", state="COMMENTED")
    app = _forge_approval(5, "aaa1111", user={"login": "forge-gate[bot]", "type": "Bot"})
    fake = FakeGitHub([quoted, other_bot, already, comment, app], WORKFLOW).install(monkeypatch)
    _run(_trusted(tmp_path), "bbb2222")
    assert [i for i, _ in fake.dismissed] == [5]


def test_no_earlier_approval_adds_nothing_to_the_note(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGitHub([], WORKFLOW).install(monkeypatch)
    note, _ = _run(_trusted(tmp_path), "bbb2222")
    assert fake.dismissed == [] and "withdrew" not in note and "⚠️" not in note


def test_a_failed_dismissal_is_reported_and_never_fails_the_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake = FakeGitHub([_forge_approval(11, "aaa1111")], WORKFLOW).install(monkeypatch)
    fake.fail_dismiss = True
    note, qualifies = _run(_trusted(tmp_path), "bbb2222")
    assert not qualifies
    assert "could not withdraw its earlier approval of `aaa1111`" in note
    assert "still counts toward merging" in note


def test_dismiss_review_calls_the_dismissals_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def request(token: str, method: str, url: str, body: dict[str, Any] | None = None) -> None:
        calls.append((method, url, body))

    monkeypatch.setattr(github, "_request", request)
    github.dismiss_review("t", "o/r", 7, 11, "needs a person")
    assert calls == [("PUT", "https://api.github.com/repos/o/r/pulls/7/reviews/11/dismissals",
                      {"message": "needs a person", "event": "DISMISS"})]  # fmt: skip
