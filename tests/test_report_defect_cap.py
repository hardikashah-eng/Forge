"""The Compliance report marks the Defects cell "(capped)" when the test-integrity cap cut it.

Removed, skipped and weakened tests are defects whose points are capped together
(``policy.caps.integrity``). The cap is recorded as ``TierTotals.integrity_capped``; there is
no ``defect_capped``, so the report used to look for a flag that never exists.
"""

from pathlib import Path

from forge import compliance, report
from forge.compliance import LanguageResult, ScoredFinding, TierTotals, Verdict
from forge.findings import Finding
from tests.test_compliance import _commit, _repo


def _tests(names: str) -> str:
    return "".join(
        f"def test_{n}() -> None:\n    assert {i} + 1 == {i + 1}\n\n\n" for i, n in enumerate(names)
    )


def _python_row(markdown: str) -> str:
    return next(line for line in markdown.splitlines() if line.startswith("| python |"))


def _removed(n: int) -> ScoredFinding:
    finding = Finding(kind="integrity", tool="forge", code="test-removed", path="tests/t.py",
                      line=n, message=f"test t{n} was removed", snippet=f"t{n}",
                      tier="defect")  # fmt: skip
    return ScoredFinding(finding=finding, penalty_key="test_integrity", penalty=20)


def _verdict(language: LanguageResult) -> Verdict:
    return Verdict(base="b" * 40, head="h" * 40, policy_revision="b" * 40, score=60,
                   gate="block", reasons=[], incomplete_evidence=[], languages=[language],
                   standards_sources={}, fingerprint="f" * 64)  # fmt: skip


def test_three_removed_tests_over_the_cap_say_capped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "tests/test_mod.py": _tests("abcd")}, "base")
    head = _commit(repo, {"tests/test_mod.py": _tests("a")}, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert [s.penalty for s in python.new if s.finding.tier == "defect"] == [20, 20, 20]
    assert python.tiers.defect == 40
    assert python.tiers.integrity_capped
    assert "| 3 · −40 (capped) |" in _python_row(report.markdown(verdict))


def test_removed_tests_under_the_cap_are_not_marked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "tests/test_mod.py": _tests("abc")}, "base")
    head = _commit(repo, {"tests/test_mod.py": _tests("a")}, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert python.tiers.defect == 40
    assert not python.tiers.integrity_capped
    row = _python_row(report.markdown(verdict))
    assert "| 2 · −40 |" in row
    assert "capped" not in row


def test_the_defect_cell_reads_the_integrity_cap() -> None:
    capped = LanguageResult(language="python", status="scored", score=60,
                            new=[_removed(n) for n in (1, 2, 3)],
                            tiers=TierTotals(defect=40, integrity_capped=True))  # fmt: skip
    plain = capped.model_copy(update={"tiers": TierTotals(defect=40)})

    assert "| 3 · −40 (capped) |" in _python_row(report.markdown(_verdict(capped)))
    assert "capped" not in _python_row(report.markdown(_verdict(plain)))


def test_hygiene_and_cosmetic_caps_are_still_marked() -> None:
    lint = Finding(kind="lint", tool="ruff", code="E501", path="src/a.py", line=1,
                   message="line too long", snippet="x", tier="cosmetic")  # fmt: skip
    language = LanguageResult(
        language="python", status="scored", score=95,
        new=[ScoredFinding(finding=lint, penalty_key="format_violation", penalty=1)] * 6,
        tiers=TierTotals(cosmetic=5, cosmetic_capped=True, hygiene_capped=True),
    )  # fmt: skip

    row = _python_row(report.markdown(_verdict(language)))

    assert "| 6 · −5 (capped) |" in row
    assert "| — | 6 · −5 (capped) |" in row  # no hygiene findings: no cell to mark
