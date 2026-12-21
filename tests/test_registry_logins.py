"""Agent registry: who holds a login once an agent is retired and re-registered."""

from pathlib import Path

import pytest

from forge import registry
from forge.registry import Decision, Entry, Identity, RegistryError

BOT = "acme-bot[bot]"


def _registry(tmp_path: Path) -> Path:
    root = tmp_path / "registry"
    registry.init(root, "demo")
    return root


def _identity(version: str = "1") -> Identity:
    return Identity(version=version, owner="platform", logins=[BOT])


def _onboard(root: Path, agent: str, tier: str = "standard") -> None:
    """An onboarding entry without a report: the gate's check reads only the decision."""
    current = registry.status(root, agent)
    assert current is not None
    entry = Entry(seq=current.entries + 1, kind="qualify", agent=agent, date="2026-12-01",
                  by="tester", identity=current.identity,
                  decision=Decision(status="onboarded", tier=tier, risk_budget=40,
                                    reason="qualified"))  # fmt: skip
    registry._write(root, entry)


def _retired_then_replaced(tmp_path: Path, old: str, new: str) -> Path:
    root = _registry(tmp_path)
    registry.register(root, old, _identity("1"), by="tester")
    _onboard(root, old, tier="legacy")
    registry.change_status(root, old, "retire", "replaced", by="tester")
    registry.register(root, new, _identity("2"), by="tester")
    _onboard(root, new)
    return root


def test_a_retired_agents_login_can_be_registered_under_a_new_name(tmp_path: Path) -> None:
    root = _registry(tmp_path)
    registry.register(root, "old-bot", _identity(), by="tester")
    registry.change_status(root, "old-bot", "retire", "replaced", by="tester")
    registry.register(root, "new-bot", _identity("2"), by="tester")
    current = registry.status(root, "new-bot")
    assert current is not None and current.identity is not None
    assert current.identity.logins == [BOT]
    assert registry.verify(root) == []


@pytest.mark.parametrize("kind", ["none", "suspend"])
def test_a_live_or_suspended_agents_login_stays_taken(tmp_path: Path, kind: str) -> None:
    root = _registry(tmp_path)
    registry.register(root, "old-bot", _identity(), by="tester")
    if kind == "suspend":
        registry.change_status(root, "old-bot", "suspend", "reverts", by="tester")
    with pytest.raises(RegistryError, match="already belong to another agent"):
        registry.register(root, "new-bot", _identity("2"), by="tester")


@pytest.mark.parametrize(("old", "new"), [("aa-old", "zz-new"), ("zz-old", "aa-new")])
def test_the_gate_checks_the_successor_not_the_retired_agent(
    tmp_path: Path, old: str, new: str
) -> None:
    root = _retired_then_replaced(tmp_path, old, new)
    result = registry.check(root, BOT)
    assert (result.agent, result.allowed, result.gate) == (new, True, "pass")
    assert result.tier == "standard"
    # the successor's own record still decides: a version it didn't qualify is blocked
    assert not registry.check(root, BOT, version="1").allowed


def test_a_suspended_or_retired_successor_still_blocks(tmp_path: Path) -> None:
    root = _retired_then_replaced(tmp_path, "aa-old", "zz-new")
    registry.change_status(root, "zz-new", "suspend", "reverts", by="tester")
    result = registry.check(root, BOT)
    assert (result.agent, result.allowed, result.gate) == ("zz-new", False, "block")
    assert "suspended" in result.message
    registry.change_status(root, "zz-new", "retire", "gone", by="tester")
    result = registry.check(root, BOT)
    assert (result.allowed, result.gate) == (False, "block")
    assert "retired" in result.message


def test_a_login_two_live_agents_hold_blocks(tmp_path: Path) -> None:
    """Two registry PRs merged in a race can both claim a login; the gate doesn't guess."""
    root = _registry(tmp_path)
    registry.register(root, "aa-bot", _identity(), by="tester")
    _onboard(root, "aa-bot")
    second = Entry(seq=1, kind="register", agent="zz-bot", date="2026-12-01", by="tester",
                   identity=_identity(), decision=Decision(status="registered"))  # fmt: skip
    registry._write(root, second)
    result = registry.check(root, BOT)
    assert (result.allowed, result.gate) == (False, "block")
    assert "aa-bot, zz-bot" in result.message
