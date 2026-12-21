"""`forge approve` trusts a REVIEW status only from the creators the target branch's policy
names (``review_approval.status_creators``); the default is GitHub Actions alone."""

import argparse
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from forge import cli, github, policy
from forge.policy import ApprovalPolicy

SHA = "a" * 40
FP = "0123456789abcdef" * 4
APP = "forge-gate[bot]"


def _status(login: str, description: str | None = None) -> dict[str, Any]:
    text = description or github.review_description(FP, "needs 1 more", False)
    return {"context": github.STATUS_CONTEXT, "creator": {"login": login}, "description": text}


def test_default_is_unchanged_github_actions_only() -> None:
    assert ApprovalPolicy().status_creators == ["github-actions[bot]"]
    assert github.current_review_verdict([_status("github-actions[bot]")]) == FP[:12]
    assert github.current_review_verdict([_status(APP)]) is None


def test_policy_and_github_defaults_agree() -> None:
    assert policy.DEFAULT_STATUS_CREATORS == github.DEFAULT_STATUS_CREATORS


def test_configured_app_is_trusted_and_others_still_are_not() -> None:
    creators = ["github-actions[bot]", APP]
    assert github.current_review_verdict([_status(APP)], creators) == FP[:12]
    assert github.current_review_verdict([_status("Forge-Gate[bot]")], creators) == FP[:12]
    assert github.current_review_verdict([_status("mallory"), _status(APP)], creators) is None
    assert github.current_review_verdict([_status("other-app[bot]")], creators) is None
    passed = _status(APP, "Forge: PASS")
    assert github.current_review_verdict([passed, _status(APP)], creators) is None


def test_app_only_list_drops_github_actions() -> None:
    assert github.current_review_verdict([_status("github-actions[bot]")], [APP]) is None


def test_a_status_with_no_creator_is_never_trusted() -> None:
    entry = {**_status(APP), "creator": None}
    assert github.current_review_verdict([entry], [APP]) is None


@pytest.mark.parametrize(
    "creators",
    [[], ["*"], ["*[bot]"], [""], ["forge gate"], ["https://github.com/apps/x"], ["a" * 40]],
)
def test_policy_rejects_anything_but_plain_logins(creators: list[str]) -> None:
    with pytest.raises(ValidationError):
        ApprovalPolicy(status_creators=creators)


def test_policy_accepts_logins_and_bot_logins() -> None:
    names = ["github-actions[bot]", APP, "forge-machine-user"]
    assert ApprovalPolicy(status_creators=names).status_creators == names


def _approve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, policy_yaml: str | None,
             entries: list[dict[str, Any]]) -> list[tuple[str, str]]:  # fmt: skip
    posted: list[tuple[str, str]] = []
    monkeypatch.setenv("FORGE_GITHUB_TOKEN", "t")
    monkeypatch.setattr(github, "statuses", lambda *a: entries)
    monkeypatch.setattr(github, "reviews", lambda *a: [])
    monkeypatch.setattr(github, "pr_author", lambda *a: "dev")

    def set_status(_t: str, _r: str, _s: str, state: str, desc: str, _u: str | None) -> None:
        posted.append((state, desc))

    monkeypatch.setattr(github, "set_status", set_status)
    path = None
    if policy_yaml is not None:
        path = tmp_path / ".forge" / "policy.yaml"
        path.parent.mkdir()
        path.write_text(policy_yaml, encoding="utf-8")
    args = argparse.Namespace(repository="o/r", pr=7, sha=SHA, policy=path, target_url=None)
    assert cli._approve(args) == 0
    return posted


def test_approve_ignores_an_app_status_without_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _approve(monkeypatch, tmp_path, None, [_status(APP)]) == []


def test_approve_acts_on_an_app_status_the_policy_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    yaml = (
        "gate:\n  review_approval:\n    status_creators:\n"
        f'      - "github-actions[bot]"\n      - "{APP}"\n'
    )
    posted = _approve(monkeypatch, tmp_path, yaml, [_status(APP)])
    assert len(posted) == 1
    state, description = posted[0]
    assert state == "pending"  # no approval yet; the verdict is the App's
    assert description.startswith(f"Forge: REVIEW (verdict {FP[:12]})")
