"""A Jest test file that fails without a failing test (it won't load, or a hook throws)
counts as a failed result, as pytest's JUnit report counts a module that fails to collect.
"""

import json
from pathlib import Path
from typing import Any

from forge import compliance, testrun
from forge.standards import Standards


def _suite(tree: Path, file: str, status: str, tests: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "name": str(tree / file),
        "status": status,
        "message": "Test suite failed to run" if status == "failed" else "",
        "assertionResults": [{"ancestorTitles": [], "title": t, "status": s} for t, s in tests],
    }


def _run(
    work: Path, which: str, suites: list[dict[str, Any]], exit_code: int, root: bool = True
) -> testrun.Run:
    """A finished Jest run on ``work/ts-<which>-tree`` whose report lists ``suites``."""
    report = work / f"ts-{which}-report"
    report.mkdir(parents=True)
    (report / "jest.json").write_text(json.dumps({"testResults": suites}))
    run = testrun.Run(language="typescript", tree="head" if which == "head" else "base",
                      tool="jest", commands=[], isolation="user", ran=False,
                      exit_code=exit_code)  # fmt: skip
    tree = work / f"ts-{which}-tree"
    tree.mkdir(parents=True, exist_ok=True)
    testrun.read_report(run, "jest", report, **({"root": tree} if root else {}))
    return run


def _outcomes(run: testrun.Run) -> list[tuple[str, str]]:
    return [(r.name, r.outcome) for r in run.results]


def test_a_test_file_that_fails_to_load_is_a_failed_result(tmp_path: Path) -> None:
    tree = tmp_path / "ts-head-tree"
    suites = [
        _suite(tree, "src/ok.test.ts", "passed", [("adds", "passed")]),
        _suite(tree, "src/broken.test.ts", "failed", []),
    ]
    run = _run(tmp_path, "head", suites, exit_code=1)
    assert _outcomes(run) == [("adds", "passed"), ("src/broken.test.ts", "failed")]
    assert run.problems == []  # the exit code now agrees with the report


def test_a_hook_that_throws_fails_its_file(tmp_path: Path) -> None:
    tree = tmp_path / "ts-head-tree"
    suites = [_suite(tree, "src/db.test.ts", "failed", [("reads", "passed")])]
    run = _run(tmp_path, "head", suites, exit_code=1)
    assert _outcomes(run) == [("reads", "passed"), ("src/db.test.ts", "failed")]


def test_a_file_with_failing_tests_adds_nothing(tmp_path: Path) -> None:
    tree = tmp_path / "ts-head-tree"
    suites = [_suite(tree, "src/a.test.ts", "failed", [("x", "failed"), ("y", "passed")])]
    run = _run(tmp_path, "head", suites, exit_code=1)
    assert _outcomes(run) == [("x", "failed"), ("y", "passed")]
    assert run.problems == []


def test_a_run_where_no_test_ran_still_has_no_results(tmp_path: Path) -> None:
    """Every file failed to load: that stays "no results", a check that couldn't run."""
    tree = tmp_path / "ts-head-tree"
    run = _run(tmp_path, "head", [_suite(tree, "a.test.ts", "failed", [])], exit_code=1)
    assert not run.ran and run.results == []
    assert run.error == (
        "the test run produced no results (exit 1): no test ran; 1 test file(s) failed: a.test.ts"
    )


def test_without_a_root_the_reported_path_is_kept(tmp_path: Path) -> None:
    tree = tmp_path / "ts-head-tree"
    file = tree / "src" / "broken.test.ts"
    suites = [
        _suite(tree, "src/ok.test.ts", "passed", [("adds", "passed")]),
        _suite(tree, "src/broken.test.ts", "failed", []),
    ]
    run = _run(tmp_path, "head", suites, exit_code=1, root=False)
    assert _outcomes(run) == [(str(file), "failed"), ("adds", "passed")]


def test_a_new_broken_file_is_charged_when_the_base_has_one_too(tmp_path: Path) -> None:
    """The base already has a file that won't load; the PR adds another. Before, both runs
    exited 1 with no failing test, so the head's problem was "also at the merge base" and
    the new file's failure passed the gate unseen."""
    base_tree, head_tree = tmp_path / "ts-base-tree", tmp_path / "ts-head-tree"
    base = _run(tmp_path, "base", [
        _suite(base_tree, "src/ok.test.ts", "passed", [("adds", "passed")]),
        _suite(base_tree, "src/old.test.ts", "failed", []),
    ], exit_code=1)  # fmt: skip
    head = _run(tmp_path, "head", [
        _suite(head_tree, "src/ok.test.ts", "passed", [("adds", "passed")]),
        _suite(head_tree, "src/old.test.ts", "failed", []),
        _suite(head_tree, "src/new.test.ts", "failed", []),
    ], exit_code=1)  # fmt: skip
    evidence = testrun.Evidence(base="b", head="h", policy_revision="p", runs=[base, head])
    out = compliance.LanguageResult(language="typescript", status="scored")
    findings = compliance._test_findings("typescript", evidence, out, set())
    assert [(f.code, f.snippet) for f in findings] == [("test-failed", "src/new.test.ts")]
    assert out.check_errors == []


def test_run_tree_names_the_file_inside_each_tree(tmp_path: Path) -> None:
    """Base and head runs use different trees; the failed file gets the same name in both."""
    template = json.dumps({"testResults": [
        _suite(Path("@TREE@"), "src/ok.test.ts", "passed", [("adds", "passed")]),
        _suite(Path("@TREE@"), "src/a.test.ts", "failed", []),
    ]})  # fmt: skip
    # A stand-in for Jest: writes that report for the tree it runs in, and exits 1.
    command = 'sed "s#@TREE@#$PWD#g" report.in > {report}/jest.json; exit 1'
    standards = Standards.model_validate(
        {"language": "typescript", "files": ["**/*.ts"],
         "tests": {"tool": "jest", "setup": [], "run": command}}
    )  # fmt: skip
    names = []
    for which in ("base", "head"):
        tree = tmp_path / f"typescript-{which}-tree"
        tree.mkdir()
        (tree / "report.in").write_text(template)
        sandbox = testrun.Sandbox(None, 60)
        run = testrun.run_tree("typescript", which, tree, [], [], [], standards, sandbox,
                               tmp_path)  # fmt: skip
        assert run.ran and run.exit_code == 1 and run.problems == [], run.error
        names.append(_outcomes(run))
    assert names == [[("adds", "passed"), ("src/a.test.ts", "failed")]] * 2
