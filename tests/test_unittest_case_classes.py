"""unittest classes not named Test…: pytest collects their test methods, so the code model,
the integrity checks and trusted test evidence see them too, named as pytest reports them."""

import subprocess
import sys
from pathlib import Path

import pytest

from forge import codemodel, compliance, integrity, testrun
from tests.test_compliance import _commit, _repo
from tests.test_testrun import _evidence

CASES = """import unittest
from unittest import TestCase


class AddCase(unittest.TestCase):
    def test_add(self):
        self.assertEqual(1 + 1, 2)


class BillingTests(TestCase):
    def test_total(self):
        self.assertEqual(sum([1, 2]), 3)

    def helper(self):
        pass


class Base(TestCase):
    def test_base(self):
        self.assertTrue(len("a"))


class Derived(Base):
    def test_derived(self):
        self.assertIn(1, [1])


class TestNamed:
    def test_named(self):
        assert 1 + 1 == 2


class Plain:
    def test_not_collected(self):
        assert 1 + 1 == 2
"""


def _tests(text: str) -> dict[str, codemodel.TestCase]:
    module = codemodel.parse("tests/test_cases.py", text)
    assert module is not None
    return {t.name: t for t in module.tests}


def test_unittest_classes_are_found_whatever_their_name() -> None:
    found = _tests(CASES)
    assert sorted(found) == [
        "AddCase.test_add",
        "Base.test_base",
        "BillingTests.test_total",
        "Derived.test_derived",
        "TestNamed.test_named",
    ]
    assert found["AddCase.test_add"].asserts == 1


def test_report_names_follow_pytest() -> None:
    found = _tests(CASES)
    assert found["AddCase.test_add"].report_name == "test_add"
    assert found["Derived.test_derived"].report_name == "test_derived"
    assert found["TestNamed.test_named"].report_name == ""  # reported as its name


def test_plain_classes_are_still_not_tests() -> None:
    found = _tests(CASES)
    assert "Plain.test_not_collected" not in found
    assert "TestNamed.test_named" in found


def test_names_match_a_real_pytest_report(tmp_path: Path) -> None:
    if subprocess.run(
        [sys.executable, "-m", "pytest", "--version"], capture_output=True
    ).returncode:
        pytest.skip("pytest can't run here")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_cases.py").write_text(CASES)
    report = tmp_path / "report"
    report.mkdir()
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--junitxml={report / 'junit.xml'}",
        ],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    reported = {r.name for r in testrun.parse("pytest", report)}
    defined = set(testrun.tests_in(tmp_path, ["tests/test_cases.py"]))
    assert defined == {
        "test_add",
        "test_base",
        "test_total",
        "test_derived",
        "TestNamed.test_named",
    }
    assert defined <= reported  # every test the code model names is in the report


BASE = """import unittest


class BillingTests(unittest.TestCase):
    def test_total(self):
        self.assertEqual(sum([1, 2]), 3)

    def test_empty(self):
        self.assertEqual(sum([]), 0)
"""


def _check(tmp_path: Path, head: str | None) -> list[tuple[str, str]]:
    base_root, head_root = tmp_path / "base", tmp_path / "head"
    for root, text in ((base_root, BASE), (head_root, head)):
        (root / "tests").mkdir(parents=True)
        if text is not None:
            (root / "tests" / "test_billing.py").write_text(text)
    rel = "tests/test_billing.py"
    found = integrity.check_tests(
        base_root, head_root, [rel] if head else [], [] if head else [rel]
    )
    return sorted((f.code, f.snippet) for f in found)


def test_skipping_a_unittest_test_is_found(tmp_path: Path) -> None:
    head = BASE.replace("    def test_total", "    @unittest.skip('later')\n    def test_total")
    assert _check(tmp_path, head) == [("test-skipped", "test_total")]


def test_removing_unittest_tests_is_found(tmp_path: Path) -> None:
    assert _check(tmp_path, None) == [
        ("test-removed", "test_empty"),
        ("test-removed", "test_total"),
    ]


def test_a_new_empty_unittest_test_is_found(tmp_path: Path) -> None:
    head = BASE + "\n    def test_new(self):\n        pass\n"
    assert _check(tmp_path, head) == [("test-without-assertions", "test_new")]


def test_same_method_names_in_two_classes_stay_apart(tmp_path: Path) -> None:
    two = BASE + "\n\nclass RefundTests(unittest.TestCase):\n    def test_total(self):\n"
    two += "        self.assertEqual(-1, -1)\n        self.assertEqual(-2, -2)\n"
    base_root, head_root = tmp_path / "base", tmp_path / "head"
    for root in (base_root, head_root):
        (root / "tests").mkdir(parents=True)
        (root / "tests" / "test_billing.py").write_text(two)
    found = integrity.check_tests(base_root, head_root, ["tests/test_billing.py"], [])
    assert found == []  # BillingTests.test_total isn't compared with RefundTests.test_total


LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
DOUBLED = "def add(a: int, b: int) -> int:\n    return 2 * (a + b)\n"
UNIT = (
    "import unittest\n\nfrom lib import add\n\n\nclass AddCase(unittest.TestCase):\n"
    "    def test_add(self) -> None:\n        self.assertEqual(add(2, 2), 4)\n\n"
    "    def test_zero(self) -> None:\n        self.assertEqual(add(0, 0), 0)\n"
)


def test_an_edited_unittest_test_that_fails_is_a_changed_expectation(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": UNIT}, "base")
    head = _commit(repo, {"lib.py": DOUBLED, "tests/test_lib.py": UNIT.replace("4)", "8)")}, "head")
    evidence = _evidence(repo, base, head)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None and head_run.ran
    assert head_run.edited_tests == ["test_add", "test_zero"]
    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    codes = {s.finding.code for r in verdict.languages for s in r.new}
    assert "test-expectation-changed" in codes
    assert "test-failed" not in codes


def test_a_weakened_unittest_test_that_fails_still_blocks(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": UNIT}, "base")
    weak = UNIT.replace("self.assertEqual(add(2, 2), 4)", "add(2, 2)")
    head = _commit(repo, {"lib.py": DOUBLED, "tests/test_lib.py": weak}, "head")
    evidence = _evidence(repo, base, head)
    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    messages = [s.finding.message for r in verdict.languages for s in r.new]
    assert any("this PR weakened that test" in m for m in messages)
    assert verdict.gate == "block"


def test_a_new_unittest_test_that_ran_is_not_listed_as_not_run(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": UNIT}, "base")
    more = UNIT.replace("AddCase", "MoreCase").replace("test_zero", "test_one")
    head = _commit(repo, {"tests/test_more.py": more}, "head")  # trusted files come from base
    evidence = _evidence(repo, base, head)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None and head_run.ran
    assert "test_one" in {r.name for r in head_run.results}
    assert head_run.new_tests_not_run == []
