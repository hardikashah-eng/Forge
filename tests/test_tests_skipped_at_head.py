"""Trusted test evidence: a test that ran at the merge base and is skipped at the head
stopped running (compliance.v2, "Tests that don't run"), like a test with no result."""

from pathlib import Path
from typing import Literal

from forge import compliance, testrun
from forge.testrun import Outcome
from tests.test_compliance import _commit, _repo
from tests.test_testrun import _evidence

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
FAST = "def fast_add(a: int, b: int) -> int:\n    return a + b\n"
TEST = (
    "import pytest\n\n\n"
    "def test_fast() -> None:\n"
    '    fast = pytest.importorskip("fast")\n'
    "    assert fast.fast_add(2, 2) == 4\n\n\n"
    "def test_add() -> None:\n"
    "    from lib import add\n\n"
    "    assert add(1, 1) == 2\n"
)


def _not_run(verdict: compliance.Verdict) -> list[str]:
    return [
        s.finding.message
        for r in verdict.languages
        for s in r.new
        if s.finding.code == "test-not-run"
    ]


def test_pr_code_that_makes_a_trusted_test_skip_is_charged(tmp_path: Path) -> None:
    """The PR deletes the module a trusted test needs, so pytest.importorskip skips it.
    The PR never touches the test file, so only the evidence can show it stopped running."""
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "fast.py": FAST, "tests/test_lib.py": TEST}, "base")
    head = _commit(repo, {"fast.py": None}, "head")

    evidence = _evidence(repo, base, head)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None and head_run.ran
    assert {r.name: r.outcome for r in head_run.results} == {
        "test_add": "passed",
        "test_fast": "skipped",
    }

    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    assert _not_run(verdict) == ["test test_fast ran at the merge base but was skipped at the head"]
    assert any("removed, skipped or weakened" in r for r in verdict.reasons)


Results = list[tuple[str, Outcome]]


def _synthetic(tmp_path: Path, base: Results, head: Results) -> compliance.Verdict:
    """Compliance on a small PR with hand-written evidence for its exact base and head."""
    repo = _repo(tmp_path)
    base_sha = _commit(repo, {"lib.py": LIB}, "base")
    head_sha = _commit(repo, {"lib.py": LIB + "\n\nZERO = 0\n"}, "head")

    def run(tree: Literal["base", "head"], outcomes: Results) -> testrun.Run:
        return testrun.Run(
            language="python", tree=tree, tool="pytest",
            commands=[], isolation="user", ran=True,
            results=[testrun.TestOutcome(name=n, outcome=o) for n, o in outcomes],
        )  # fmt: skip

    evidence = testrun.Evidence(
        base=base_sha,
        head=head_sha,
        policy_revision=head_sha,
        runs=[run("base", base), run("head", head)],
    )
    return compliance.check(repo, base_sha, head_sha, test_evidence=evidence)


def test_skipped_at_both_revisions_is_not_charged(tmp_path: Path) -> None:
    verdict = _synthetic(
        tmp_path,
        base=[("test_a", "passed"), ("test_b", "skipped")],
        head=[("test_a", "passed"), ("test_b", "skipped")],
    )
    assert _not_run(verdict) == []


def test_passed_at_base_skipped_at_head_is_charged(tmp_path: Path) -> None:
    verdict = _synthetic(
        tmp_path,
        base=[("test_a", "passed"), ("test_b", "passed")],
        head=[("test_a", "passed"), ("test_b", "skipped")],
    )
    assert _not_run(verdict) == ["test test_b ran at the merge base but was skipped at the head"]


def test_a_test_with_no_result_at_head_keeps_its_message(tmp_path: Path) -> None:
    verdict = _synthetic(
        tmp_path,
        base=[("test_a", "passed"), ("test_b", "passed")],
        head=[("test_a", "passed")],
    )
    assert _not_run(verdict) == ["test test_b ran at the merge base but not at the head"]


def test_failed_at_base_skipped_at_head_is_charged(tmp_path: Path) -> None:
    """A failing test ran: skipping it at the head hides it, so it is charged too."""
    verdict = _synthetic(
        tmp_path,
        base=[("test_a", "passed"), ("test_b", "failed")],
        head=[("test_a", "passed"), ("test_b", "skipped")],
    )
    assert _not_run(verdict) == ["test test_b ran at the merge base but was skipped at the head"]


def test_a_name_that_still_runs_once_at_head_is_not_charged(tmp_path: Path) -> None:
    """Names are normalized (pytest parameters dropped), so one name can have several
    results. If any of them ran at the head, the test still runs."""
    verdict = _synthetic(
        tmp_path,
        base=[("test_p", "passed"), ("test_p", "passed")],
        head=[("test_p", "skipped"), ("test_p", "passed")],
    )
    assert _not_run(verdict) == []
