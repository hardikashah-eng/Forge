"""Tests in nested pytest classes keep their whole class path in test evidence.

pytest's JUnit report writes ``classname="tests.test_lib.TestOuter.TestInner"``. The code
model names that test ``TestOuter.TestInner.test_add``; test evidence used to keep only the
innermost class (``TestInner.test_add``), so edited, weakened and new tests in nested
classes never matched their results.
"""

import subprocess
import sys
from pathlib import Path

from forge import codemodel, compliance, covmap, testrun
from tests.test_compliance import _commit, _repo
from tests.test_testrun import _evidence

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
DOUBLED = "def add(a: int, b: int) -> int:\n    return 2 * (a + b)\n"
NESTED = (
    "from lib import add\n\n\nclass TestOuter:\n    class TestInner:\n"
    "        def test_add(self) -> None:\n            assert add(2, 2) == 4\n\n"
    "    def test_zero(self) -> None:\n        assert add(0, 0) == 0\n\n\n"
    "def test_plain() -> None:\n    assert add(0, 0) == 0\n"
)
FLAT = "from lib import add\n\n\ndef test_flat() -> None:\n    assert add(2, 2) == 4\n"


def _report(tmp_path: Path, cases: list[tuple[str, str]]) -> Path:
    report = tmp_path / "report"
    report.mkdir()
    body = "".join(f'<testcase classname="{c}" name="{n}" time="0.1"/>' for c, n in cases)
    (report / "junit.xml").write_text(
        f'<?xml version="1.0"?><testsuites><testsuite name="pytest">{body}</testsuite></testsuites>'
    )
    return report


def test_junit_keeps_every_enclosing_class(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        [
            ("tests.test_lib.TestOuter.TestInner", "test_add"),
            ("tests.test_lib.TestOuter", "test_zero"),
            ("tests.test_lib", "test_plain"),
        ],
    )
    names = [r.name for r in testrun.parse("pytest", report)]
    module = codemodel.parse("tests/test_lib.py", NESTED)
    assert module is not None
    assert sorted(names) == sorted(t.name for t in module.tests)
    assert "TestOuter.TestInner.test_add" in names


def test_junit_names_without_nesting_are_unchanged(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        [
            ("tests.test_lib.TestOuter", "test_zero"),
            ("tests.test_lib", "test_plain"),
            ("TestSuite", "case"),  # one part: still a class, as before
            ("tests.test_lib.Helper.TestInner", "test_x"),  # stops at a non-Test class
            ("TestPkg.test_lib", "test_y"),  # a module part is never a class
        ],
    )
    names = sorted(r.name for r in testrun.parse("pytest", report))
    assert names == [
        "TestInner.test_x",
        "TestOuter.test_zero",
        "TestSuite.case",
        "test_plain",
        "test_y",
    ]


def test_coverage_map_names_nested_classes_like_test_evidence() -> None:
    assert (
        covmap.name_of("tests/test_lib.py::TestOuter::TestInner::test_add")
        == "TestOuter.TestInner.test_add"
    )
    assert covmap.name_of("tests/test_lib.py::TestOuter::test_zero") == "TestOuter.test_zero"
    assert covmap.name_of("tests/test_lib.py::test_plain[1]") == "test_plain"


def test_real_pytest_report_matches_node_ids(tmp_path: Path) -> None:
    (tmp_path / "lib.py").write_text(LIB)
    (tmp_path / "test_lib.py").write_text(NESTED)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         f"--junitxml={tmp_path / 'report' / 'junit.xml'}", "test_lib.py"],
        cwd=tmp_path, capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert run.returncode == 0, run.stdout + run.stderr
    names = sorted(r.name for r in testrun.parse("pytest", tmp_path / "report"))
    node_ids = [
        "test_lib.py::TestOuter::TestInner::test_add",
        "test_lib.py::TestOuter::test_zero",
        "test_lib.py::test_plain",
    ]
    assert names == sorted(covmap.name_of(n) for n in node_ids)


def test_an_edited_nested_test_that_fails_is_a_changed_expectation(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": NESTED}, "base")
    new_test = NESTED.replace("add(2, 2) == 4", "add(2, 2) == 8")
    head = _commit(repo, {"lib.py": DOUBLED, "tests/test_lib.py": new_test}, "head")
    evidence = _evidence(repo, base, head)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None and head_run.ran, head_run
    assert "TestOuter.TestInner.test_add" in head_run.edited_tests

    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    found = {(s.finding.code, s.finding.snippet) for r in verdict.languages for s in r.new}
    assert ("test-expectation-changed", "TestOuter.TestInner.test_add") in found
    assert not any(code == "test-failed" for code, _ in found)
    assert not any("test(s) fail" in r for r in verdict.reasons)


def test_a_new_nested_test_that_ran_is_not_listed_as_not_run(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_flat.py": FLAT}, "base")
    head = _commit(repo, {"lib.py": LIB + "\n", "tests/test_lib.py": NESTED}, "head")
    evidence = _evidence(repo, base, head)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None and head_run.ran, head_run
    assert {r.name for r in head_run.results} >= {"TestOuter.TestInner.test_add"}
    assert head_run.new_tests_not_run == []

    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    assert not any("didn't run" in i for i in verdict.incomplete_evidence)
