"""The agent-registry gate fails closed on a malformed check result, never open or with a crash."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forge import github, platform_post


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "agent.json"
    path.write_text(text, encoding="utf-8")
    return path


def _check(tmp_path: Path, **fields: Any) -> Path:
    return _write(tmp_path, json.dumps({"login": "x", "agent": "a", "message": "m", **fields}))


@pytest.mark.parametrize("text", ["[]", '"x"', "null", "3", "true", '["allowed"]'])
@pytest.mark.parametrize("required", [True, False])
def test_json_that_is_not_an_object_blocks(tmp_path: Path, text: str, required: bool) -> None:
    gate, note = platform_post.agent_gate(_write(tmp_path, text), "pass", required, risk=10)
    assert gate == "block"
    assert "Agent registry" in note


def test_undecodable_bytes_block(tmp_path: Path) -> None:
    path = tmp_path / "agent.json"
    path.write_bytes(b"\xff\xfe{")
    assert platform_post.agent_gate(path, "pass", True)[0] == "block"


@pytest.mark.parametrize("budget", ["lots", "", [], {}, True, float("inf"), float("nan")])
def test_a_risk_budget_that_is_not_a_number_blocks(tmp_path: Path, budget: Any) -> None:
    path = _check(tmp_path, allowed=True, gate="pass", risk_budget=budget)
    gate, note = platform_post.agent_gate(path, "pass", True, risk=10)
    assert gate == "block"
    assert "not a number" in note


def test_a_numeric_risk_budget_still_works(tmp_path: Path) -> None:
    for budget in (30, "30", 30.0):
        path = _check(tmp_path, allowed=True, gate="pass", risk_budget=budget)
        assert platform_post.agent_gate(path, "pass", risk=30)[0] == "pass"
        assert platform_post.agent_gate(path, "pass", risk=31)[0] == "block"
    path = _check(tmp_path, allowed=True, gate="pass", risk_budget="lots")
    # Without a Risk score there is nothing to compare, but the budget is still malformed.
    assert platform_post.agent_gate(path, "pass", risk=None)[0] == "block"


@pytest.mark.parametrize("allowed", ["false", "true", 1, "yes", None, [], {"x": 1}])
def test_only_a_json_true_allows(tmp_path: Path, allowed: Any) -> None:
    path = _check(tmp_path, allowed=allowed)
    assert platform_post.agent_gate(path, "pass")[0] == "block"


@pytest.mark.parametrize("level", ["deny", "BLOCK", "", "None", "fail"])
def test_an_unknown_gate_level_blocks_and_maps_to_a_status(tmp_path: Path, level: str) -> None:
    path = _check(tmp_path, allowed=False, gate=level)
    gate, _ = platform_post.agent_gate(path, "pass")
    assert gate == "block"
    assert github.status_for(gate, {"block"}) == ("failure", "Forge: BLOCK")


def test_a_known_refusal_level_is_unchanged(tmp_path: Path) -> None:
    path = _check(tmp_path, allowed=False, gate="review")
    assert platform_post.agent_gate(path, "pass")[0] == "review"
    assert platform_post.agent_gate(path, "block")[0] == "block"
    path = _check(tmp_path, allowed=True, gate="pass")
    assert platform_post.agent_gate(path, "review")[0] == "review"
