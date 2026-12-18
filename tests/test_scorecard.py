from pathlib import Path

import pytest

from forge import report, scorecard
from forge.dimensions.compliance import Compliance
from tests.test_compliance import BASE_MOD, HEAD_MOD, _commit, _repo


def _change(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/mod.py": BASE_MOD}, "base")
    head = _commit(repo, {"src/pkg/mod.py": HEAD_MOD}, "head")
    return repo, base, head


def test_scorecard_includes_compliance_and_explains_it(tmp_path: Path) -> None:
    repo, base, head = _change(tmp_path)

    card = scorecard.score(repo, base, head)

    compliance = card.dimension("compliance")
    assert compliance is not None
    assert compliance.score == 80
    assert compliance.spec_path == "scoring/compliance.v1.md"
    text = report.scorecard_markdown(card)
    assert "Forge scorecard" in text
    assert "spec/scoring/compliance.v1.md" in text


def test_scorecard_is_reproducible(tmp_path: Path) -> None:
    repo, base, head = _change(tmp_path)
    cards = [scorecard.score(repo, base, head) for _ in range(3)]
    assert len({c.fingerprint for c in cards}) == 1


def test_tampered_spec_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Compliance, "spec_sha256", "0" * 64)
    repo, base, head = _change(tmp_path)

    card = scorecard.score(repo, base, head)

    compliance = card.dimension("compliance")
    assert compliance is not None
    assert compliance.score is None
    assert card.gate == "block"


def test_policy_can_disable_a_dimension_but_not_change_its_formula(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    policy = "dimensions:\n  compliance:\n    enabled: false\n"
    base = _commit(repo, {"src/pkg/__init__.py": "", ".forge/policy.yaml": policy}, "base")
    head = _commit(repo, {"src/pkg/mod.py": "VALUE: int = 1\n"}, "head")

    card = scorecard.score(repo, base, head)

    assert card.dimension("compliance") is None
