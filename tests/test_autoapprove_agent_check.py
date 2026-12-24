"""Auto-approval reads the agent registry check fail closed.

Only a JSON ``true`` ``allowed`` for a named, registered agent lets an agent's PR qualify;
a login the registry doesn't know is never treated as a person.
"""

import argparse
import json
from pathlib import Path
from typing import Any, cast

import pytest

from forge import autoapprove, github
from forge.commands import auto_approval
from forge.policy import AutoApprovePolicy

AGENTS = AutoApprovePolicy(mode="dry_run")  # authors: onboarded_agents
PEOPLE = AutoApprovePolicy(mode="dry_run", authors="people")
ANYONE = AutoApprovePolicy(mode="dry_run", authors="anyone")


@pytest.fixture
def root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    files = [{"filename": "src/ui/button.py", "additions": 5, "deletions": 1}]
    monkeypatch.setattr(github, "pr_files", lambda *a: files)
    monkeypatch.setattr(github, "reviews", lambda *a: [])
    (tmp_path / ".forge").mkdir()
    (tmp_path / ".forge" / "risk-profile.yaml").write_text("default: 0.2\n", encoding="utf-8")
    return tmp_path


def _qualifies(root: Path, policy: AutoApprovePolicy, check: Any, author_type: str) -> bool:
    _, decision = autoapprove.for_pr("t", "o/r", 7, "abc", "pass", policy, root,
                                     check, author_type)  # fmt: skip
    return decision.qualifies


@pytest.mark.parametrize("allowed", ["false", "no", "0", "true", 1, [True], {"x": 1}])
def test_only_json_true_allows_an_agent(root: Path, allowed: Any) -> None:
    check = {"agent": "coder", "allowed": allowed}
    assert not _qualifies(root, AGENTS, check, "Bot")
    assert not _qualifies(root, ANYONE, check, "Bot")


def test_a_json_true_still_allows_an_onboarded_agent(root: Path) -> None:
    check = {"agent": "coder", "allowed": True}
    assert _qualifies(root, AGENTS, check, "Bot")
    assert _qualifies(root, ANYONE, check, "Bot")


@pytest.mark.parametrize("check", [["allowed"], "allowed", 1])
def test_a_check_that_is_not_an_object_holds_the_pr(root: Path, check: Any) -> None:
    for policy in (AGENTS, PEOPLE, ANYONE):
        assert not _qualifies(root, policy, cast(Any, check), "Bot")


@pytest.mark.parametrize("policy", [PEOPLE, ANYONE])
def test_an_unregistered_bot_is_not_a_person(root: Path, policy: AutoApprovePolicy) -> None:
    # What `forge agent check` writes for a login the registry doesn't know when the
    # registry's unregistered_agent is "pass": the gate lets it through, but it isn't
    # onboarded, and it isn't a person either.
    check = {"login": "helper[bot]", "agent": None, "allowed": True, "gate": "pass"}
    assert not _qualifies(root, policy, check, "Bot")


def test_a_person_still_qualifies_under_people(root: Path) -> None:
    check = {"login": "dev", "agent": None, "allowed": True, "gate": "pass"}
    assert _qualifies(root, PEOPLE, check, "User")
    assert _qualifies(root, PEOPLE, None, "User")


def test_forge_post_reads_a_string_false_as_not_allowed(root: Path) -> None:
    (root / ".forge" / "policy.yaml").write_text("auto_approve:\n  mode: dry_run\n",
                                                 encoding="utf-8")  # fmt: skip
    agent_json = root / "agent.json"
    agent_json.write_text(json.dumps({"agent": "coder", "allowed": "false"}), encoding="utf-8")
    args = argparse.Namespace(policy=root / ".forge" / "policy.yaml", repository="o/r", pr=7,
                              sha="abc", agent_check=agent_json, author_type="Bot")  # fmt: skip
    note = auto_approval.post_note(args, "t", "pass")
    assert "qualifies=false" in note and "would approve" not in note


@pytest.mark.parametrize(
    ("check", "author_type", "expected"),
    [
        (None, "Bot", ("agent", False)),
        (None, "User", ("person", False)),
        ({"agent": "coder", "allowed": True}, "Bot", ("agent", True)),
        ({"agent": "coder", "allowed": True}, "User", ("agent", True)),
        ({"agent": "coder", "allowed": "false"}, "Bot", ("agent", False)),
        ({"agent": "coder"}, "Bot", ("agent", False)),
        ({"agent": None, "allowed": True}, "Bot", ("agent", False)),
        ({"agent": None, "allowed": True}, "User", ("person", False)),
        ({"agent": True, "allowed": True}, "Bot", ("agent", False)),
        (["allowed"], "User", ("agent", False)),
    ],
)
def test_author_of(check: Any, author_type: str, expected: tuple[str, bool]) -> None:
    assert autoapprove.author_of(check, author_type) == expected
