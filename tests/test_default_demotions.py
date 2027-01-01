"""Default demotions: without a policy setting, dimensions the published proof report found no
better than PR size don't gate. Deterministic checks (Compliance with test integrity, Breaks,
Security, Structure's new-import-cycle rule) still do."""

import json
from pathlib import Path

import pytest

from forge import demotion, report, scorecard
from forge.policy import (
    DEFAULT_INFORMATIONAL,
    DEFAULT_RULES_ONLY,
    DEFAULTS_REPORT,
    EVIDENCE_DIMENSIONS,
    Policy,
    informational,
    score_gates,
)
from tests.test_compliance import _commit, _repo
from tests.test_dim_complexity import SIMPLE, TANGLED

ROOT = Path(__file__).resolve().parents[1]
OFF = "gate:\n  default_demotions: false\n"


def test_the_defaults_follow_the_published_report() -> None:
    assert (ROOT / DEFAULTS_REPORT).is_file()
    verdicts = json.loads((ROOT / DEFAULTS_REPORT.replace(".md", "-dimension-verdicts.json"))
                          .read_text())  # fmt: skip
    for dimension_id in DEFAULT_INFORMATIONAL | DEFAULT_RULES_ONLY:
        assert verdicts[dimension_id] == "informational", dimension_id
    # Every dimension the report demoted is either demoted by default or keeps a
    # deterministic rule that the replay didn't measure (Breaks, Structure).
    kept_for_rules = {"breaks"} | DEFAULT_RULES_ONLY
    for dimension_id, verdict in verdicts.items():
        if verdict == "informational":
            assert dimension_id in DEFAULT_INFORMATIONAL | kept_for_rules, dimension_id
    assert not (DEFAULT_INFORMATIONAL | DEFAULT_RULES_ONLY) & EVIDENCE_DIMENSIONS


def test_no_policy_means_the_defaults() -> None:
    policy = Policy()
    for dimension_id in DEFAULT_INFORMATIONAL:
        assert informational(dimension_id, policy) == (True, True)
    for dimension_id in ("breaks", "compliance", "security", "structure"):
        assert informational(dimension_id, policy) == (False, False)
    assert not score_gates("structure", policy)
    assert score_gates("breaks", policy) and score_gates("compliance", policy)


def test_the_policy_always_wins() -> None:
    restored = Policy.model_validate(
        {"dimensions": {"risk": {"informational": False}, "structure": {"gate_on_score": True}}}
    )
    assert informational("risk", restored) == (False, False)
    assert score_gates("structure", restored)
    assert informational("scope", restored) == (True, True)
    demoted = Policy.model_validate({"dimensions": {"breaks": {"informational": True}}})
    assert informational("breaks", demoted) == (True, False)
    off = Policy.model_validate({"gate": {"default_demotions": False}})
    assert not any(informational(d, off)[0] for d in DEFAULT_INFORMATIONAL)
    assert score_gates("structure", off)


def test_requiring_a_risk_profile_keeps_risk_gating() -> None:
    policy = Policy.model_validate({"gate": {"require_risk_profile": True}})
    assert informational("risk", policy) == (False, False)
    assert informational("scope", policy) == (True, True)


@pytest.mark.parametrize("dimension_id", sorted(EVIDENCE_DIMENSIONS))
def test_evidence_scores_always_gate(dimension_id: str) -> None:
    with pytest.raises(ValueError, match="always gates"):
        Policy.model_validate({"dimensions": {dimension_id: {"gate_on_score": False}}})


def _tangled(tmp_path: Path, policy: str = "") -> scorecard.Scorecard:
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {"src/pkg/__init__.py": "", "src/pkg/route.py": SIMPLE}
    base = _commit(repo, files | ({".forge/policy.yaml": policy} if policy else {}), "base")
    head = _commit(repo, {"src/pkg/route.py": TANGLED}, "head")
    return scorecard.score(repo, base, head, only=["complexity"])


def test_a_weak_predictor_is_shown_but_does_not_gate(tmp_path: Path) -> None:
    card = _tangled(tmp_path / "default")
    d = card.dimension("complexity")
    assert d is not None and card.gate == d.gate == "pass"
    assert d.extra["undemoted_gate"] == "review" and d.extra["informational_by_default"]
    assert f"informational by default ({DEFAULTS_REPORT})" in report.scorecard_markdown(card)
    before = _tangled(tmp_path / "off", OFF)
    assert before.gate == "review"
    assert before.fingerprint != card.fingerprint


def _cycle(tmp_path: Path, policy: str = "") -> scorecard.Scorecard:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {
        "src/pkg/__init__.py": "", "src/pkg/a.py": "from pkg import b\n",
        "src/pkg/b.py": "VALUE = 1\n",
    }  # fmt: skip
    base = _commit(repo, files | ({".forge/policy.yaml": policy} if policy else {}), "base")
    head = _commit(repo, {"src/pkg/b.py": "from pkg import a\n\nVALUE = 1\n"}, "head")
    return scorecard.score(repo, base, head, only=["structure"])


def test_a_new_import_cycle_still_blocks_by_default(tmp_path: Path) -> None:
    card = _cycle(tmp_path)
    assert card.gate == "block"
    assert any("new import cycle" in r for r in card.dimensions[0].reasons)


def test_demoted_by_default_and_by_policy_read_differently(tmp_path: Path) -> None:
    policy = Policy.model_validate({"dimensions": {"complexity": {"informational": True}}})
    assert demotion.demoted("complexity", policy) and demotion.demoted("complexity", Policy())
    card = _tangled(tmp_path, "dimensions:\n  complexity:\n    informational: true\n")
    assert "informational by policy" in report.scorecard_markdown(card)
