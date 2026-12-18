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
    assert compliance.spec_path == "scoring/compliance.v2.md"
    text = report.scorecard_markdown(card)
    assert "Forge scorecard" in text
    assert "spec/scoring/compliance.v2.md" in text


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


def test_only_real_trailers_count(tmp_path: Path) -> None:
    from forge.context import open_context
    from tests.test_compliance import _git

    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "a\n"}, "base")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m",
         "Subject\n\nA sentence that wraps so the next line starts with\n"
         "Forge-Scope: words that are not a trailer.\n\nMore text.")  # fmt: skip
    (repo / "c.txt").write_text("c\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Second\n\nForge-Scope: src/auth/**, docs/**")

    with open_context(repo, base, "HEAD") as ctx:
        assert ctx.trailers("Forge-Scope") == ["src/auth/**, docs/**"]
