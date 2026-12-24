"""The Compliance scorecard rows say what the score took: capped tiers are marked, and test
bypasses lose at most the integrity cap, as in spec/scoring/compliance.v2.md step 6."""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from forge import compliance
from forge import spec as spec_mod
from forge.dimensions import DimensionResult, Signal
from forge.dimensions.compliance import Compliance
from forge.findings import Finding, Kind
from forge.policy import Caps, Policy
from forge.report import explain_markdown


def _scored(path: str, line: int, key: str, penalty: int, kind: Kind) -> compliance.ScoredFinding:
    finding = Finding(kind=kind, tool="forge", code=key, path=path, line=line,
                      message=key.replace("_", " "), snippet="", tier="defect")  # fmt: skip
    return compliance.ScoredFinding(finding=finding, penalty_key=key, penalty=penalty)


def _removed_tests(count: int) -> list[compliance.ScoredFinding]:
    return [_scored("tests/test_a.py", i, "test_integrity", 20, "integrity") for i in range(count)]


def _bypasses(count: int) -> list[compliance.ScoredFinding]:
    return [_scored(".github/workflows/ci.yml", i, "test_bypass", 40, "rule") for i in range(count)]


def _score(
    monkeypatch: pytest.MonkeyPatch,
    *,
    tiers: compliance.TierTotals,
    new: list[compliance.ScoredFinding],
    bypass: list[compliance.ScoredFinding] | None = None,
    declared: list[str] | None = None,
    policy: Policy | None = None,
) -> DimensionResult:
    lang = compliance.LanguageResult(language="python", status="scored", new=new, tiers=tiers)
    verdict = compliance.Verdict(
        base="b", head="h", policy_revision="p", score=60, gate="review", reasons=["r"],
        incomplete_evidence=[], languages=[lang], test_bypass=bypass or [],
        test_changes_declared=declared or [], standards_sources={}, fingerprint="f",
    )  # fmt: skip
    monkeypatch.setattr(compliance, "check_in", lambda ctx: verdict)
    dimension = Compliance()
    spec = spec_mod.load(dimension.spec_file, dimension.spec_sha256)
    ctx = cast(Any, SimpleNamespace(policy=policy or Policy()))
    return dimension.score(ctx, spec)


def _signal(result: DimensionResult, signal_id: str) -> Signal:
    return next(s for s in result.signals if s.id == signal_id)


def test_defect_row_is_marked_capped_when_test_integrity_hit_its_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Three removed tests cost 60; the score takes 40, so the row must say capped.
    tiers = compliance.TierTotals(defect=40, integrity_capped=True)
    result = _score(monkeypatch, tiers=tiers, new=_removed_tests(3))
    defect = _signal(result, "python.defect")
    assert (defect.raw, defect.points, defect.detail) == (3.0, 40.0, "capped")


def test_defect_row_is_not_marked_capped_under_the_integrity_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tiers = compliance.TierTotals(defect=40)
    result = _score(monkeypatch, tiers=tiers, new=_removed_tests(2))
    assert _signal(result, "python.defect").detail == ""


def test_hygiene_and_cosmetic_caps_are_still_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    tiers = compliance.TierTotals(hygiene=15, cosmetic=5, hygiene_capped=True, cosmetic_capped=True)
    result = _score(monkeypatch, tiers=tiers, new=[])
    assert _signal(result, "python.hygiene").detail == "capped"
    assert _signal(result, "python.cosmetic").detail == "capped"
    assert _signal(result, "python.defect").detail == ""


def test_bypass_row_loses_at_most_the_integrity_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    # Two bypasses cost 80 before the cap; Compliance_ci = 100 - min(80, 40).
    result = _score(monkeypatch, tiers=compliance.TierTotals(), new=[], bypass=_bypasses(2))
    bypass = _signal(result, "tests.bypass")
    assert (bypass.raw, bypass.points, bypass.detail) == (2.0, 40.0, "capped")
    # Each finding still shows its own penalty.
    assert [i.message.split()[0] for i in result.items] == ["−40", "−40"]


def test_bypass_row_at_the_cap_is_not_capped_and_keeps_declared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _score(monkeypatch, tiers=compliance.TierTotals(), new=[], bypass=_bypasses(1),
                    declared=["moved the slow suite to nightly"])  # fmt: skip
    bypass = _signal(result, "tests.bypass")
    assert (bypass.points, bypass.detail) == (40.0, "declared")


def test_bypass_row_follows_the_policy_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = Policy(caps=Caps(integrity=100))
    result = _score(monkeypatch, tiers=compliance.TierTotals(), new=[], bypass=_bypasses(2),
                    policy=policy)  # fmt: skip
    bypass = _signal(result, "tests.bypass")
    assert (bypass.points, bypass.detail) == (80.0, "")


def test_explain_table_shows_both_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    tiers = compliance.TierTotals(defect=40, integrity_capped=True)
    result = _score(monkeypatch, tiers=tiers, new=_removed_tests(3), bypass=_bypasses(2))
    text = explain_markdown(result)
    assert "| python defect findings | 3 | 40 (capped) |" in text
    assert "| changes that stop tests running or failing CI | 2 | 40 (capped) |" in text
