"""The gate can't be passed by default: REVIEW needs a bound human approval, a configured
agent registry fails closed, agent risk budgets are enforced, and Risk without a reviewed
profile says it isn't enforced."""

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from forge import approval, cli, github, scorecard
from forge.policy import ApprovalPolicy
from tests.test_compliance import _commit, _repo
from tests.test_dim_risk import CHANGED, CODE

SHA = "a" * 40
OLD = "b" * 40
FP = "0123456789abcdef" * 4


def _review(login: str, state: str = "APPROVED", sha: str = SHA, body: str = "",
            assoc: str = "MEMBER", kind: str = "User") -> dict[str, Any]:  # fmt: skip
    return {"user": {"login": login, "type": kind}, "state": state, "commit_id": sha,
            "body": body, "author_association": assoc}  # fmt: skip


def test_approval_must_be_on_the_exact_commit() -> None:
    policy = ApprovalPolicy()
    assert not approval.evaluate([_review("ann", sha=OLD)], SHA, "bot", policy, FP).approved
    assert approval.evaluate([_review("ann")], SHA, "bot", policy, FP).approved


def test_author_bots_and_outsiders_cannot_approve() -> None:
    policy = ApprovalPolicy()
    found = [
        _review("dev"),  # the author
        _review("helper[bot]"),
        _review("robot", kind="Bot"),
        _review("drive-by", assoc="CONTRIBUTOR"),
    ]
    decision = approval.evaluate(found, SHA, "dev", policy, FP)
    assert not decision.approved
    assert decision.approvers == []


def test_changes_requested_later_cancels_an_approval() -> None:
    found = [_review("ann"), _review("ann", state="CHANGES_REQUESTED")]
    decision = approval.evaluate(found, SHA, "dev", ApprovalPolicy(), FP)
    assert not decision.approved
    assert "changes requested by ann" in decision.reason


def test_verdict_binding_and_named_approvers() -> None:
    policy = ApprovalPolicy(bind="verdict", approvers=["lead"], min_approvals=1)
    plain = [_review("lead"), _review("ann", body=f"Forge-Approve: {FP[:12]}")]
    assert not approval.evaluate(plain, SHA, "dev", policy, FP).approved
    bound = [_review("lead", body=f"ok\nForge-Approve: {FP[:12]}")]
    assert approval.evaluate(bound, SHA, "dev", policy, FP).approved
    assert not approval.evaluate(bound, SHA, "dev", policy, "f" * 64).approved


def test_min_approvals() -> None:
    policy = ApprovalPolicy(min_approvals=2)
    assert not approval.evaluate([_review("ann")], SHA, "dev", policy, FP).approved
    assert approval.evaluate([_review("ann"), _review("bo")], SHA, "dev", policy, FP).approved


def _check(tmp_path: Path, **fields: Any) -> Path:
    path = tmp_path / "agent.json"
    path.write_text(json.dumps({"login": "x", "agent": "a", "message": "m", **fields}))
    return path


def test_configured_registry_fails_closed(tmp_path: Path) -> None:
    missing = tmp_path / "nope.json"
    assert cli._agent_gate(missing, "pass", required=True)[0] == "block"
    assert cli._agent_gate(missing, "pass", required=False)[0] == "pass"
    garbled = tmp_path / "bad.json"
    garbled.write_text("{")
    assert cli._agent_gate(garbled, "pass", required=True)[0] == "block"


def test_registry_refusal_raises_the_gate(tmp_path: Path) -> None:
    path = _check(tmp_path, allowed=False, gate="review")
    assert cli._agent_gate(path, "pass")[0] == "review"
    assert cli._agent_gate(path, "block")[0] == "block"


def test_risk_budget_is_enforced(tmp_path: Path) -> None:
    path = _check(tmp_path, allowed=True, gate="pass", risk_budget=30)
    assert cli._agent_gate(path, "pass", risk=30)[0] == "pass"
    gate, note = cli._agent_gate(path, "pass", risk=31)
    assert gate == "block"
    assert "risk budget of 30" in note


def test_current_review_verdict_trusts_only_the_gate() -> None:
    gate = {"context": github.STATUS_CONTEXT, "creator": {"login": "github-actions[bot]"},
            "description": github.review_description(FP, "needs 1 more", False)}  # fmt: skip
    assert github.current_review_verdict([gate]) == FP[:12]
    forged = {**gate, "creator": {"login": "mallory"}}
    assert github.current_review_verdict([forged, gate]) is None
    passed = {**gate, "description": "Forge: PASS"}
    assert github.current_review_verdict([passed, gate]) is None


def test_review_status_is_pending_until_approved(monkeypatch: pytest.MonkeyPatch) -> None:
    found: list[dict[str, Any]] = []
    monkeypatch.setattr(github, "reviews", lambda *a: found)
    monkeypatch.setattr(github, "pr_author", lambda *a: "dev")
    args = argparse.Namespace(policy=None, repository="o/r", pr=7, sha=SHA)
    state, description = cli._review_status(args, "t", FP)
    assert state == "pending"
    assert description.startswith(f"Forge: REVIEW (verdict {FP[:12]})")
    found.append(_review("ann"))
    assert cli._review_status(args, "t", FP)[0] == "success"


def test_risk_without_a_profile_is_flagged_and_can_require_review(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/car/__init__.py": "", "src/car/brake.py": CODE}, "base")
    head = _commit(repo, {"src/car/brake.py": CHANGED}, "head")
    d = scorecard.score(repo, base, head, only=["risk"]).dimension("risk")
    assert d is not None
    assert d.gate == "pass"
    assert any("can't exceed 20" in i for i in d.incomplete)

    strict = tmp_path / "strict"
    strict.mkdir()
    repo = _repo(strict)
    base = _commit(repo, {"src/car/__init__.py": "", "src/car/brake.py": CODE,
                          ".forge/policy.yaml": "gate:\n  require_risk_profile: true\n"},
                   "base")  # fmt: skip
    head = _commit(repo, {"src/car/brake.py": CHANGED}, "head")
    d = scorecard.score(repo, base, head, only=["risk"]).dimension("risk")
    assert d is not None
    assert d.gate == "review"
    assert any("requires a reviewed risk profile" in r for r in d.reasons)
