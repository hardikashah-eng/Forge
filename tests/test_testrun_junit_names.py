"""Test evidence: JUnit test names are spelled the way the code model spells them.

pytest's JUnit ``classname`` is ``pkg.module.TestClass``, so a class-based test becomes
``TestClass.test_name``. ctest's ``classname`` is the test's own name (``Suite.TestName``
for GoogleTest, ``TestParser`` for a plain ``add_test``), so the pytest rule mustn't apply
to it: a GoogleTest test whose name starts with ``Test`` would be reported as
``TestName.Suite.TestName`` and never match ``TEST(Suite, TestName)``.
"""

from pathlib import Path
from typing import Literal

import pytest

from forge import compliance, testrun

CTEST = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="Linux-c++" tests="5" failures="1" disabled="1" skipped="1">
  <testcase name="Parser.TestEmpty" classname="Parser.TestEmpty" status="fail">
    <failure message="Failed"/>
  </testcase>
  <testcase name="Parser.Basic" classname="Parser.Basic" status="run"/>
  <testcase name="TestParser" classname="TestParser" status="run"/>
  <testcase name="Lexer.TestSkip" classname="Lexer.TestSkip" status="notrun">
    <skipped message="Disabled"/>
  </testcase>
  <testcase name="Lexer.TestTokens" classname="Lexer.TestTokens" status="run"/>
</testsuite>
"""

PYTEST = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="3" failures="1" skipped="0" errors="0">
  <testcase classname="tests.test_grade" name="test_edges[1-2]"/>
  <testcase classname="tests.test_grade.TestGrade" name="test_rounding">
    <failure message="assert 1 == 2"/>
  </testcase>
  <testcase classname="tests.TestData.test_load" name="test_csv"/>
</testsuite></testsuites>
"""


def _outcomes(tmp_path: Path, tool: str, text: str) -> list[testrun.TestOutcome]:
    (tmp_path / testrun.REPORT_FILES[tool]).write_text(text, encoding="utf-8")
    return testrun.parse(tool, tmp_path)


def _parse(tmp_path: Path, tool: str, text: str) -> dict[str, str]:
    return {r.name: r.outcome for r in _outcomes(tmp_path, tool, text)}


def test_ctest_names_are_left_as_ctest_wrote_them(tmp_path: Path) -> None:
    assert _parse(tmp_path, "ctest", CTEST) == {
        "Parser.TestEmpty": "failed",
        "Parser.Basic": "passed",
        "TestParser": "passed",
        "Lexer.TestSkip": "skipped",
        "Lexer.TestTokens": "passed",
    }


def test_pytest_class_tests_keep_their_class(tmp_path: Path) -> None:
    assert _parse(tmp_path, "pytest", PYTEST) == {
        "test_edges": "passed",
        "TestGrade.test_rounding": "failed",
        "test_csv": "passed",  # a module-level test in a folder called TestData
    }


@pytest.mark.parametrize("tool", ["ctest", "vitest"])
def test_only_pytest_reports_get_a_class_prefix(tmp_path: Path, tool: str) -> None:
    report = '<testsuite><testcase classname="Suite.TestName" name="Suite.TestName"/></testsuite>'
    assert _parse(tmp_path, tool, report) == {"Suite.TestName": "passed"}


def _run(
    tree: Literal["base", "head"], results: list[testrun.TestOutcome], edited: list[str]
) -> testrun.Run:
    failed = any(r.outcome == "failed" for r in results)
    return testrun.Run(
        language="cpp", tree=tree, tool="ctest", commands=[], isolation="user", ran=True,
        exit_code=1 if failed else 0, edited_tests=edited, results=results,
    )  # fmt: skip


def test_an_edited_googletest_test_that_fails_goes_to_review(tmp_path: Path) -> None:
    """compliance.v2, *Test evidence*: a failing test the PR edited is a changed
    expectation for a human to confirm, matched by the code model's ``Suite.Name``."""
    passing = CTEST.replace('status="fail"', 'status="run"').replace(
        '<failure message="Failed"/>', ""
    )
    base = _outcomes(tmp_path, "ctest", passing)
    head = _outcomes(tmp_path, "ctest", CTEST)
    evidence = testrun.Evidence(
        base="b" * 40, head="h" * 40, policy_revision="p" * 40,
        runs=[_run("base", base, []), _run("head", head, ["Parser.TestEmpty"])],
    )  # fmt: skip
    out = compliance.LanguageResult(language="cpp", status="scored")
    findings = compliance._test_findings("cpp", evidence, out, weakened=set())
    assert [(f.code, f.snippet) for f in findings] == [
        ("test-expectation-changed", "Parser.TestEmpty")
    ]
