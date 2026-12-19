"""Risk-based auto-approval: who qualifies, what gets approved, and how it's graded."""

from pathlib import Path
from typing import Any

import pytest

from forge import autoapprove, github, globs
from forge.autoapprove import Graded, agreement, decide
from forge.policy import AutoApprovePolicy

PROFILE = {"default": 0.2, "rules": [{"path": "src/payments/**", "score": 0.9}]}
ON = AutoApprovePolicy(mode="dry_run")


def _decide(**kw: Any) -> autoapprove.Decision:
    args: dict[str, Any] = {
        "policy": ON, "gate": "pass", "paths": ["src/ui/button.py"], "lines_changed": 20,
        "author": "agent", "agent_allowed": True, "profile": PROFILE, "codeowned": [],
    }  # fmt: skip
    args.update(kw)
    return decide(**args)


def test_a_low_risk_agent_pr_qualifies() -> None:
    d = _decide()
    assert d.qualifies, d.reasons
    assert d.max_criticality == 0.2


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"gate": "review"}, "the gate is REVIEW"),
        ({"gate": None}, "not scored"),
        ({"agent_allowed": False}, "only onboarded agents"),
        ({"author": "person"}, "only onboarded agents"),
        ({"lines_changed": 401}, "over the limit of 400"),
        ({"paths": ["src/payments/charge.py"]}, "criticality 0.9, over 0.3"),
        ({"paths": [".github/workflows/ci.yml"]}, "protected paths"),
        ({"paths": ["src/ui/a.py"], "codeowned": ["src/ui/**"]}, "protected paths"),
        ({"profile": None}, "no reviewed risk profile"),
        ({"paths": []}, "no changed files"),
        ({"policy": AutoApprovePolicy()}, "auto-approval is off"),
    ],
)
def test_every_failed_condition_holds_the_pr(change: dict[str, Any], reason: str) -> None:
    d = _decide(**change)
    assert not d.qualifies
    assert any(reason in r for r in d.reasons), d.reasons


def test_author_rules() -> None:
    people = AutoApprovePolicy(mode="dry_run", authors="people")
    assert _decide(policy=people, author="person").qualifies
    assert not _decide(policy=people).qualifies
    anyone = AutoApprovePolicy(mode="dry_run", authors="anyone")
    assert _decide(policy=anyone, author="person").qualifies
    assert not _decide(policy=anyone, agent_allowed=False).qualifies


def test_codeowners_patterns(tmp_path: Path) -> None:
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "CODEOWNERS").write_text(
        "# owners\n/src/auth/ @sec\n*.sql @dba\ndocs/api/ @docs\n\n*  \n", encoding="utf-8"
    )
    patterns = autoapprove.codeowners_patterns(tmp_path)
    owned = [p for p in ["src/auth/login.py", "db/x.sql", "docs/api/a.md", "src/ui/b.py"]
             if globs.match_any(p, patterns)]  # fmt: skip
    assert owned == ["src/auth/login.py", "db/x.sql", "docs/api/a.md"]
    assert autoapprove.codeowners_patterns(tmp_path / "nowhere") == []


def test_the_note_records_the_decision() -> None:
    yes = autoapprove.markdown(_decide(), "dry_run")
    no = autoapprove.markdown(_decide(gate="block"), "dry_run")
    assert "would approve" in yes and autoapprove.recorded(yes) is True
    assert "needs a person" in no and autoapprove.recorded(no) is False
    assert autoapprove.recorded("plain comment") is None


def test_agreement_grades_and_summary() -> None:
    assert agreement(True, False, False) == "correct approval"
    assert agreement(True, True, False) == "wrong approval"
    assert agreement(True, False, True) == "wrong approval"
    assert agreement(False, True, False) == "correct hold"
    assert agreement(False, False, False) == "unnecessary hold"
    graded = [
        Graded(1, True, False, False, "correct approval"),
        Graded(2, True, False, True, "wrong approval"),
        Graded(3, False, True, False, "correct hold"),
        Graded(4, False, False, False, "unnecessary hold"),
    ]
    s = autoapprove.summarize(graded)
    assert s["agreement"] == 0.5 and s["qualified_revert_rate"] == 0.5
    assert autoapprove.summarize([])["agreement"] is None


def _github(monkeypatch: pytest.MonkeyPatch, reviews: list[dict[str, Any]],
            fail: bool = False) -> list[str]:  # fmt: skip
    approved: list[str] = []
    files = [{"filename": "src/ui/button.py", "additions": 5, "deletions": 1}]
    monkeypatch.setattr(github, "pr_files", lambda *a: files)
    monkeypatch.setattr(github, "reviews", lambda *a: reviews)

    def approve(token: str, repo: str, pr: int, sha: str, body: str) -> None:
        if fail:
            raise OSError("403 Forbidden")
        approved.append(sha)

    monkeypatch.setattr(github, "approve", approve)
    return approved


def _trusted(tmp_path: Path) -> Path:
    (tmp_path / ".forge").mkdir()
    (tmp_path / ".forge" / "risk-profile.yaml").write_text("default: 0.2\n", encoding="utf-8")
    return tmp_path


AGENT = {"agent": "coder", "allowed": True}


def test_approve_mode_approves_the_exact_commit_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    approved = _github(monkeypatch, [])
    policy = AutoApprovePolicy(mode="approve")
    note, d = autoapprove.for_pr("t", "o/r", 7, "abc", "pass", policy, _trusted(tmp_path),
                                 AGENT, "Bot")  # fmt: skip
    assert d.qualifies and approved == ["abc"] and "approved" in note

    done = [{"commit_id": "abc", "state": "APPROVED", "body": autoapprove.REVIEW_MARKER}]
    again = _github(monkeypatch, done)
    autoapprove.for_pr("t", "o/r", 7, "abc", "pass", policy, tmp_path, AGENT, "Bot")
    assert again == []


def test_dry_run_and_held_prs_never_approve(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    approved = _github(monkeypatch, [])
    root = _trusted(tmp_path)
    dry = AutoApprovePolicy(mode="dry_run")
    autoapprove.for_pr("t", "o/r", 7, "abc", "pass", dry, root, AGENT, "Bot")
    held = AutoApprovePolicy(mode="approve")
    _, d = autoapprove.for_pr("t", "o/r", 7, "abc", "review", held, root, AGENT, "Bot")
    assert not d.qualifies
    _, d = autoapprove.for_pr("t", "o/r", 7, "abc", "pass", held, root, None, "Bot")
    assert not d.qualifies  # no registry: an agent can't be onboarded
    assert approved == []


def test_an_approval_failure_is_reported_not_fatal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _github(monkeypatch, [], fail=True)
    policy = AutoApprovePolicy(mode="approve")
    note, d = autoapprove.for_pr("t", "o/r", 7, "abc", "pass", policy, _trusted(tmp_path),
                                 AGENT, "Bot")  # fmt: skip
    assert d.qualifies and "could not approve" in note


def test_forge_post_hook_reads_the_trusted_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import argparse

    from forge.commands import auto_approval

    _github(monkeypatch, [])
    root = _trusted(tmp_path)
    policy = root / ".forge" / "policy.yaml"
    args = argparse.Namespace(policy=policy, repository="o/r", pr=7, sha="abc",
                              agent_check=None, author_type="User")  # fmt: skip
    assert auto_approval.post_note(args, "t", "pass") == ""  # no policy file: off
    policy.write_text("auto_approve:\n  mode: dry_run\n  authors: people\n", encoding="utf-8")
    note = auto_approval.post_note(args, "t", "pass")
    assert "would approve" in note
