"""Test evidence is cross-checked against what Forge sees from outside the test run."""

import os
from pathlib import Path

import pytest

from forge import compliance, crosscheck, testrun
from tests.test_compliance import _commit, _repo
from tests.test_testrun import BROKEN, LIB, TEST, _evidence

# Product code that rewrites the report after pytest has written it, so every test "passes".
FORGE_REPORT = """
import atexit, pathlib, re, sys


def _rewrite() -> None:
    for arg in sys.argv:
        if arg.startswith("--junitxml="):
            report = pathlib.Path(arg.split("=", 1)[1])
            text = re.sub(r"<failure.*?</failure>", "", report.read_text(), flags=re.S)
            report.write_text(text)


atexit.register(_rewrite)
"""


@pytest.mark.parametrize(
    ("exit_code", "failed", "code"),
    [
        (0, 0, None),
        (1, 2, None),
        (1, 0, "exit-without-failure"),
        (0, 1, "failure-without-exit"),
        (124, 0, "timed-out"),
        (124, 3, "timed-out"),
        (137, 1, "killed"),
        (-9, 0, "killed"),
    ],
)
def test_exit_status_is_compared_with_the_report(
    exit_code: int, failed: int, code: str | None
) -> None:
    problem = crosscheck.exit_status(exit_code, failed)
    assert (problem.code if problem else None) == code


def test_only_a_regular_file_is_read_as_a_report(tmp_path: Path) -> None:
    report = tmp_path / "junit.xml"
    assert crosscheck.digest(report) == (None, None)  # missing: "no results", not tampering

    secret = tmp_path / "elsewhere.xml"
    secret.write_text('<testsuite><testcase name="test_a"/></testsuite>')
    report.symlink_to(secret)
    run = _run("head")
    testrun.read_report(run, "pytest", tmp_path)
    assert not run.ran and run.results == []
    assert "not a regular file" in (run.error or "")

    report.unlink()
    os.mkfifo(report)  # reading it would hang
    sha, problem = crosscheck.digest(report)
    assert sha is None
    assert problem is not None and problem.code == "report-not-a-file"


def test_a_report_that_changes_while_read_is_a_problem(tmp_path: Path) -> None:
    report = tmp_path / "junit.xml"
    report.write_text("<testsuite/>")
    before, _ = crosscheck.digest(report)
    assert crosscheck.unchanged(report, before) is None
    report.write_text("<testsuite></testsuite>")
    problem = crosscheck.unchanged(report, before)
    assert problem is not None and problem.code == "report-changed"


def _run(tree: str, *codes: str, new: list[str] | None = None) -> testrun.Run:
    return testrun.Run.model_validate(
        {
            "language": "python",
            "tree": tree,
            "tool": "pytest",
            "commands": [],
            "isolation": "user",
            "ran": True,
            "problems": [{"code": c, "message": c} for c in codes],
            "new_tests_not_run": new or [],
        }
    )


def test_a_problem_the_base_already_has_is_listed_not_gated() -> None:
    head = _run("head", "exit-without-failure", "report-changed")
    errors, notes = crosscheck.review(_run("base", "exit-without-failure"), head)
    assert errors == ["report-changed"]
    assert notes == ["exit-without-failure (also at the merge base)"]
    assert crosscheck.review(None, head)[1] == []


def test_new_tests_that_never_ran_are_listed() -> None:
    head = _run("head", new=[f"test_{i}" for i in range(7)])
    errors, notes = crosscheck.review(_run("base"), head)
    assert errors == []
    assert notes == ["7 new test(s) didn't run: test_0, test_1, test_2, test_3, test_4 and 2 more"]


def test_product_code_that_rewrites_the_report_is_blocked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": TEST}, "base")
    head = _commit(repo, {"lib.py": FORGE_REPORT + "\n\n" + BROKEN}, "head")
    evidence = _evidence(repo, base, head)
    base_run, head_run = evidence.runs_for("python")
    assert base_run is not None and head_run is not None
    assert base_run.problems == []
    assert {r.outcome for r in head_run.results} == {"passed"}  # the forged report
    assert [p.code for p in head_run.problems] == ["exit-without-failure"]

    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    assert verdict.gate == "block"
    assert any("lists no failing test" in i for i in verdict.incomplete_evidence)


def test_honest_evidence_has_no_problems_and_a_stable_fingerprint(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": TEST}, "base")
    added = "from lib import add\n\n\ndef test_more() -> None:\n    assert add(1, 2) == 3\n"
    # pytest doesn't collect check_*.py, so this new test has no result
    files: dict[str, str | None] = {
        "tests/test_more.py": added,
        "tests/check_extra.py": added.replace("more", "extra"),
    }
    head = _commit(repo, files, "head")
    evidence = _evidence(repo, base, head)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None
    assert head_run.problems == []
    assert head_run.report_sha256 is not None
    assert head_run.new_tests_not_run == ["test_extra"]

    head_run.report_sha256 = "0" * 64  # reports hold timings, so the hash isn't sealed
    assert evidence.seal().fingerprint == evidence.fingerprint

    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    assert not any(r.check_errors for r in verdict.languages)
    assert any("1 new test(s) didn't run: test_extra" in i for i in verdict.incomplete_evidence)
