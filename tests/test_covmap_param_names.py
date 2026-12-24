"""Coverage-map test names for parametrized node ids whose parameters hold ``::`` or
brackets: they must match the names test evidence gives the same tests, or the map
reports them as unmapped and ``forge mutate`` can't pair them with the oracle."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import covmap, standards, testrun

# (pytest node id, the junit testcase name pytest writes for it, its junit class name)
CASES = [
    ("tests/test_a.py::test_x[std::vector]", "test_x[std::vector]", "tests.test_a"),
    ("tests/test_a.py::test_x[a::b::c]", "test_x[a::b::c]", "tests.test_a"),
    ("tests/test_a.py::test_x[[1, 2]]", "test_x[[1, 2]]", "tests.test_a"),
    ("tests/test_a.py::test_x[]]", "test_x[]]", "tests.test_a"),
    ("tests/test_a.py::TestGrade::test_y[ns::T]", "test_y[ns::T]", "tests.test_a.TestGrade"),
    ("tests/test_a.py::TestA::test_z[x::TestB::y]", "test_z[x::TestB::y]", "tests.test_a.TestA"),
    ("tests/[odd]/test_a.py::test_w[p]", "test_w[p]", "tests.[odd].test_a"),
]


def _junit_name(name: str, classname: str) -> str:
    """The name test evidence gives a junit testcase (as testrun._junit spells it)."""
    last = classname.split(".")[-1]
    if last[:1].isupper() and last.startswith("Test"):
        name = f"{last}.{name}"
    return testrun.normalize(name)


@pytest.mark.parametrize(("node_id", "junit", "classname"), CASES)
def test_parameters_with_separators_keep_the_test_name(
    node_id: str, junit: str, classname: str
) -> None:
    assert covmap.name_of(node_id) == _junit_name(junit, classname)


def test_names_without_parameters_are_unchanged() -> None:
    assert covmap.name_of("tests/test_a.py::test_x") == "test_x"
    assert covmap.name_of("tests/test_a.py::TestA::TestB::test_y[a]") == "TestA.TestB.test_y"
    assert covmap.name_of("test_x") == "test_x"


def test_parametrized_tests_with_separators_are_not_unmapped(tmp_path: Path) -> None:
    out = tmp_path / "coverage.jsonl"
    records: list[dict[str, Any]] = [
        {"test": node, "outcome": "passed", "lines": {}} for node, _, _ in CASES
    ]
    records.append({"session": True, "lines": {}})
    out.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    run = testrun.Run(
        language="python", tree="head", tool="pytest", commands=["pytest"],
        isolation="none", ran=True, exit_code=0,
        results=[testrun.TestOutcome(name=_junit_name(n, c), outcome="passed")
                 for _, n, c in CASES],
    )  # fmt: skip
    cmap = covmap.CoverageMap(base="b", head="h", policy_revision="p", status="n/a")
    python = standards.load("python").standards
    covmap.fill(cmap, out, run, tmp_path, python, timeout=60)
    assert cmap.unmapped == []
    assert {t.name for t in cmap.tests} == {r.name for r in run.results}
