"""Trust and anti-gaming behaviour: fail closed, trusted policy, isolation, test integrity."""

from pathlib import Path

import pytest

from forge import compliance
from forge.runners import RunResult
from forge.runners.python import PythonRunner
from tests.test_compliance import _commit, _git, _repo

TESTS_BASE = """def test_a() -> None:
    assert 1 + 1 == 2
    assert 2 + 2 == 4


def test_b() -> None:
    assert True


def test_c() -> None:
    assert "x"
"""

TESTS_HEAD = """import pytest


def test_a() -> None:
    assert 1 + 1 == 2


@pytest.mark.skip(reason="flaky")
def test_c() -> None:
    assert "x"
"""


def test_pr_code_is_never_imported_by_the_tools(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    marker = tmp_path / "pwned"
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    payload = f"open({str(marker)!r}, 'w').write('x')\n"
    head = _commit(
        repo,
        {
            "mypy/__init__.py": payload,
            "mypy/__main__.py": payload,
            "ruff/__init__.py": payload,
            "ruff/__main__.py": payload,
            "src/pkg/mod.py": "VALUE: int = 1\n",
        },
        "head",
    )

    verdict = compliance.check(repo, base, head)

    assert not marker.exists()
    assert "typecheck" in verdict.languages[0].checks_run
    assert "lint" in verdict.languages[0].checks_run


def test_unscored_language_is_not_a_silent_pass(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"README.md": "x\n"}, "base")
    head = _commit(repo, {"cmd/main.go": "package main\n\nfunc main() {}\n"}, "head")

    verdict = compliance.check(repo, base, head)

    assert verdict.gate == "review"
    assert verdict.incomplete_evidence


def test_toolchain_mismatch_blocks(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    pin = "language: python\ntoolchain:\n  ruff: '0.0.1'\n"
    base = _commit(repo, {"src/pkg/__init__.py": "", ".forge/standards/python.yaml": pin}, "base")
    head = _commit(repo, {"src/pkg/mod.py": "VALUE: int = 1\n"}, "head")

    verdict = compliance.check(repo, base, head)

    assert verdict.gate == "block"
    assert any("ruff" in item for item in verdict.incomplete_evidence)


def test_check_that_cannot_run_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: PythonRunner, *args: object) -> None:
        result = args[-1]
        assert isinstance(result, RunResult)
        result.checks_failed_to_run["typecheck"] = "mypy crashed"

    monkeypatch.setattr(PythonRunner, "_typecheck", broken)
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/mod.py": "VALUE: int = 1\n"}, "head")

    verdict = compliance.check(repo, base, head)

    assert verdict.gate == "block"


def test_policy_comes_from_the_target_tip_not_the_merge_base(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    fork_point = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    _git(repo, "checkout", "-q", "-b", "feature")
    _commit(repo, {"src/pkg/talk.py": 'def talk() -> None:\n    print("hi")\n'}, "feature")
    _git(repo, "checkout", "-q", "main")
    stricter = (
        "language: python\nrules:\n  - id: py.no-print-in-library\n    title: t\n"
        "    description: d\n    rationale: r\n    severity: block\n"
        "    check: { ruff: [T201] }\n    status: active\n"
    )
    _commit(repo, {".forge/standards/python.yaml": stricter}, "tighten policy on main")
    # T201 is not in the default ruff selection; select it so the rule can fire.
    select = "language: python\nchecks:\n  lint: { select: [E, F, T20] }\n"
    _commit(repo, {".forge/standards/python.yaml": stricter + select.split("\n", 1)[1]}, "select")

    on_tip = compliance.check(repo, "main", "feature")
    on_old = compliance.check(repo, "main", "feature", policy_ref=fork_point)

    assert on_tip.gate == "block"
    assert on_old.gate == "pass"


def test_style_noise_is_capped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    long_lines = "".join(f"NAME_{i}: str = '{'x' * 100}'\n" for i in range(30))
    head = _commit(repo, {"src/pkg/consts.py": long_lines}, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert len(python.new) >= 30
    assert python.tiers.cosmetic == 5
    assert python.tiers.cosmetic_capped
    assert verdict.score == 95
    assert verdict.gate == "pass"


def test_removed_skipped_and_weakened_tests_are_caught(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"tests/test_math.py": TESTS_BASE}, "base")
    head = _commit(repo, {"tests/test_math.py": TESTS_HEAD}, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    codes = sorted(s.finding.code for s in python.new if s.finding.kind == "integrity")
    assert codes == ["assertions-reduced", "test-removed", "test-skipped"]
    assert verdict.gate == "review"


def test_moving_a_test_is_not_removing_it(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"tests/test_math.py": TESTS_BASE}, "base")
    head = _commit(
        repo,
        {"tests/test_math.py": None, "tests/test_moved.py": TESTS_BASE},
        "move",
    )

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert [s for s in python.new if s.finding.kind == "integrity"] == []


def test_missing_dependency_is_evidence_not_a_defect(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(
        repo, {"src/pkg/uses.py": "from notarealpkg import thing\n\nVALUE = thing\n"}, "head"
    )

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert python.evidence_gaps
    assert verdict.score == 100
    assert verdict.gate == "pass"
    assert verdict.incomplete_evidence


def test_repeated_runs_are_identical(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"tests/test_math.py": TESTS_BASE, "src/pkg/__init__.py": ""}, "base")
    head = _commit(
        repo,
        {"tests/test_math.py": TESTS_HEAD, "src/pkg/mod.py": "def f(x):\n    return x\n"},
        "head",
    )

    runs = [compliance.check(repo, base, head) for _ in range(3)]

    assert len({r.fingerprint for r in runs}) == 1
    assert len({(r.score, r.gate) for r in runs}) == 1


def test_repeated_finding_code_has_diminishing_cost(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    bad = "".join(f'def f{i}() -> int:\n    return "x{i}"\n\n\n' for i in range(5))
    head = _commit(repo, {"src/pkg/bad.py": bad.rstrip() + "\n"}, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    points = [s.penalty for s in python.new if s.finding.code == "return-value"]
    assert points == [10, 10, 10, 1, 1]
    assert verdict.score == 68
