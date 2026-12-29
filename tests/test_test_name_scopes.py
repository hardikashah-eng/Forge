"""Test evidence: two tests with the same name in different files are different tests.

Runners name tests without their file (JUnit's ``name``, Go's ``Test``, Cargo's last path
segment), so ``tests/test_a.py::test_parse`` and ``tests/test_b.py::test_parse`` were both
``test_parse``. A failure of one at the merge base then hid a new failure of the other at
the head (compliance.v2, "Failures"). Results now carry the runner's scope for the test,
and a failure is new unless that same test, scope and name, failed at the base.
"""

import hashlib
import json
from pathlib import Path
from typing import Literal

from forge import compliance, testrun
from forge.testrun import Outcome
from tests.test_compliance import _commit, _repo
from tests.test_testrun import _evidence

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
BROKEN = "def add(a: int, b: int) -> int:\n    return a - b\n"
KNOWN_FAILURE = "def test_parse() -> None:\n    assert False, 'fails on the target branch'\n"
USES_ADD = "from lib import add\n\n\ndef test_parse() -> None:\n    assert add(2, 2) == 4\n"


def _codes(verdict: compliance.Verdict, code: str) -> list[str]:
    return [s.finding.message for r in verdict.languages for s in r.new if s.finding.code == code]


def test_a_failure_at_the_base_doesnt_hide_a_same_named_test_breaking(tmp_path: Path) -> None:
    """tests/test_a.py::test_parse already fails on the target branch. The PR breaks the
    function tests/test_b.py::test_parse checks: that new failure is charged."""
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {
        "lib.py": LIB,
        "tests/test_a.py": KNOWN_FAILURE,
        "tests/test_b.py": USES_ADD,
    }
    base = _commit(repo, files, "base")
    head = _commit(repo, {"lib.py": BROKEN}, "head")

    evidence = _evidence(repo, base, head)
    base_run, head_run = evidence.runs_for("python")
    assert base_run is not None and head_run is not None
    assert sorted((r.scope, r.outcome) for r in base_run.results) == [
        ("tests.test_a", "failed"),
        ("tests.test_b", "passed"),
    ]
    assert {r.key: r.outcome for r in head_run.results} == {
        ("tests.test_a", "test_parse"): "failed",
        ("tests.test_b", "test_parse"): "failed",
    }

    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    assert _codes(verdict, "test-failed") == ["test test_parse fails (it passes at the merge base)"]
    assert any("test(s) fail" in r for r in verdict.reasons)


Results = list[tuple[str | None, str, Outcome]]


def _synthetic(tmp_path: Path, base: Results, head: Results) -> compliance.Verdict:
    """Compliance on a small PR with hand-written evidence for its exact base and head."""
    repo = _repo(tmp_path)
    base_sha = _commit(repo, {"lib.py": LIB}, "base")
    head_sha = _commit(repo, {"lib.py": LIB + "\n\nZERO = 0\n"}, "head")

    def run(tree: Literal["base", "head"], results: Results) -> testrun.Run:
        outcomes = [testrun.TestOutcome(name=n, outcome=o, scope=s) for s, n, o in results]
        return testrun.Run(language="python", tree=tree, tool="pytest", commands=[],
                           isolation="user", ran=True, results=outcomes)  # fmt: skip

    evidence = testrun.Evidence(
        base=base_sha,
        head=head_sha,
        policy_revision=head_sha,
        runs=[run("base", base), run("head", head)],
    )
    return compliance.check(repo, base_sha, head_sha, test_evidence=evidence)


def test_the_same_test_failing_at_both_revisions_is_not_charged(tmp_path: Path) -> None:
    verdict = _synthetic(
        tmp_path,
        base=[("tests.test_a", "test_parse", "failed"), ("tests.test_b", "test_parse", "passed")],
        head=[("tests.test_a", "test_parse", "failed"), ("tests.test_b", "test_parse", "passed")],
    )
    assert _codes(verdict, "test-failed") == []


def test_another_files_test_failing_at_the_head_is_charged(tmp_path: Path) -> None:
    verdict = _synthetic(
        tmp_path,
        base=[("tests.test_a", "test_parse", "failed"), ("tests.test_b", "test_parse", "passed")],
        head=[("tests.test_a", "test_parse", "passed"), ("tests.test_b", "test_parse", "failed")],
    )
    assert _codes(verdict, "test-failed") == ["test test_parse fails (it passes at the merge base)"]


def test_evidence_without_scopes_compares_names_as_before(tmp_path: Path) -> None:
    verdict = _synthetic(
        tmp_path,
        base=[(None, "test_parse", "failed"), (None, "test_parse", "passed")],
        head=[(None, "test_parse", "failed"), (None, "test_parse", "failed")],
    )
    assert _codes(verdict, "test-failed") == []


# ── where each runner's report says a test lives ────────────────────────────────────


def _report(tmp_path: Path, file: str, text: str, which: str = "head") -> Path:
    report = tmp_path / f"lang-{which}-report"
    report.mkdir()
    (report / file).write_text(text)
    return report


def test_junit_scope_is_the_classname(tmp_path: Path) -> None:
    xml = (
        "<testsuites><testsuite>"
        '<testcase classname="tests.test_a" name="test_parse"><failure/></testcase>'
        '<testcase classname="tests.test_b" name="test_parse"/>'
        '<testcase classname="tests.test_c.TestThing" name="test_it"/>'
        '<testcase name="test_bare"/>'
        "</testsuite></testsuites>"
    )
    results = testrun.parse("pytest", _report(tmp_path, "junit.xml", xml))
    assert [(r.scope, r.name, r.outcome) for r in results] == [
        ("tests.test_c.TestThing", "TestThing.test_it", "passed"),
        (None, "test_bare", "passed"),
        ("tests.test_a", "test_parse", "failed"),
        ("tests.test_b", "test_parse", "passed"),
    ]


def test_go_scope_is_the_package(tmp_path: Path) -> None:
    events = [
        {"Package": "example.com/m/a", "Test": "TestParse", "Action": "fail"},
        {"Package": "example.com/m/b", "Test": "TestParse", "Action": "pass"},
        {"Package": "example.com/m/b", "Test": "TestParse/sub", "Action": "fail"},
    ]
    text = "\n".join(json.dumps(e) for e in events)
    results = testrun.parse("go-test", _report(tmp_path, "go.json", text))
    assert sorted((r.scope, r.name, r.outcome) for r in results) == [
        ("example.com/m/a", "TestParse", "failed"),
        ("example.com/m/b", "TestParse", "passed"),
    ]


def test_cargo_scope_is_the_test_binary_and_module(tmp_path: Path) -> None:
    text = (
        "     Running unittests src/lib.rs (target/debug/deps/m-0123456789abcdef)\n"
        "test parse::tests::it_works ... ok\n"
        "test it_works ... FAILED\n"
        "     Running tests/cli.rs (target/debug/deps/cli-fedcba9876543210)\n"
        "test it_works ... ok\n"
        "     Running target/debug/deps/old-0123456789abcdef\n"
        "test it_works ... ignored\n"
    )
    results = testrun.parse("cargo-test", _report(tmp_path, "cargo.txt", text))
    assert sorted((r.scope or "", r.name, r.outcome) for r in results) == [
        ("target/debug/deps/old", "it_works", "skipped"),
        ("tests/cli.rs", "it_works", "passed"),
        ("unittests src/lib.rs", "it_works", "failed"),
        ("unittests src/lib.rs parse::tests", "it_works", "passed"),
    ]


def test_jest_scope_is_the_file_inside_the_runs_tree(tmp_path: Path) -> None:
    tree = tmp_path / "lang-base-tree"
    data = {
        "testResults": [
            {
                "name": str(tree / "src" / "a.test.js"),
                "assertionResults": [{"title": "parses", "status": "failed"}],
            },
            {
                "name": str(tree / "src" / "b.test.js"),
                "assertionResults": [{"title": "parses", "status": "passed"}],
            },
            {
                "name": str(tmp_path / "elsewhere" / "c.test.js"),
                "assertionResults": [{"title": "parses", "status": "passed"}],
            },
        ]
    }
    report = _report(tmp_path, "jest.json", json.dumps(data), which="base")
    results = testrun.parse("jest", report)
    assert sorted((r.scope or "", r.outcome) for r in results) == [
        ("", "passed"),
        ("src/a.test.js", "failed"),
        ("src/b.test.js", "passed"),
    ]
    assert {r.name for r in results} == {"parses"}


# ── the evidence's seal ─────────────────────────────────────────────────────────────


def _evidence_with(scope: str | None) -> testrun.Evidence:
    result = testrun.TestOutcome(name="test_parse", outcome="passed", scope=scope)
    run = testrun.Run(language="python", tree="head", tool="pytest", commands=[],
                      isolation="user", ran=True, results=[result])  # fmt: skip
    return testrun.Evidence(base="b" * 40, head="h" * 40, policy_revision="p" * 40, runs=[run])


def test_evidence_without_scopes_seals_as_it_did_before_scopes(tmp_path: Path) -> None:
    # A literal historical sealed payload, before scopes and the runner-shard plan.
    # Do not derive its shape from the current model: new optional fields would then
    # silently become part of what was claimed to be the historical fingerprint.
    payload = {
        "forge_version": "0.1.0",
        "base": "b" * 40,
        "head": "h" * 40,
        "policy_revision": "p" * 40,
        "runs": [
            {
                "language": "python",
                "tree": "head",
                "tool": "pytest",
                "commands": [],
                "isolation": "user",
                "ran": True,
                "exit_code": None,
                "error": None,
                "results": [{"name": "test_parse", "outcome": "passed"}],
                "trusted_tests": [],
                "edited_tests": [],
                "restored": [],
                "ignored": [],
                "problems": [],
                "new_tests_not_run": [],
            }
        ],
    }
    before = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert before == "b49830fe2b2c108852db03185e4f6e7dbbdd17aaa74519908c454d0a0768d05d"
    evidence = _evidence_with(None).model_copy(update={"forge_version": "0.1.0"})
    assert evidence.seal().fingerprint == before
    receipt = tmp_path / "legacy-evidence.json"
    receipt.write_text(json.dumps({**payload, "fingerprint": before}))
    loaded = testrun.load(receipt)
    assert loaded.planned_shards is None
    assert loaded.seal().fingerprint == before

    # The plan must participate in new fingerprints, including on the wire.
    planned = loaded.model_copy(update={"planned_shards": ["python"]}).seal()
    assert planned.fingerprint != before
    receipt.write_text(planned.model_dump_json())
    assert testrun.load(receipt) == planned


def test_a_results_scope_is_sealed() -> None:
    sealed = _evidence_with("tests.test_a").seal()
    assert sealed.fingerprint != _evidence_with("tests.test_b").seal().fingerprint
    assert sealed.fingerprint != _evidence_with(None).seal().fingerprint
