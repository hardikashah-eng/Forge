"""Per-test coverage map (FRG-06a): the same PR gives the same map every run, and
``forge mutate`` that runs only the covering tests reaches the same verdicts as the whole
suite."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from forge import cli, covmap, mutation, standards
from forge.context import open_context
from tests.test_compliance import _commit, _repo
from tests.test_mutation import _can_sandbox

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
LIB_TEST = "from lib import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n"
GRADE = LIB + (
    "\n\nDEBUG = False\n"  # line 5: runs on import
    "\n\ndef threshold() -> int:\n"  # line 8
    "    return 90\n"  # line 9: runs in a module-scoped fixture
    "\n\ndef grade(score: int) -> str:\n"  # line 12
    "    if score >= threshold():\n"  # line 13
    '        return "A"\n'  # line 14
    '    return "pass"\n'  # line 15
    "\n\ndef unused(x: int) -> int:\n"  # line 18
    "    return x * 2\n"  # line 19: no test executes it
)
GRADE_TEST = (
    "import pytest\n\nimport lib\nfrom lib import grade, threshold\n\n\n"
    '@pytest.fixture(scope="module")\n'
    "def limit() -> int:\n    return threshold()\n\n\n"
    "def test_edges() -> None:\n"
    '    assert grade(90) == "A"\n    assert grade(89) == "pass"\n\n\n'
    "def test_limit(limit: int) -> None:\n    assert limit == 90\n\n\n"
    "def test_debug_is_off() -> None:\n    assert lib.DEBUG is False\n\n\n"
    '@pytest.mark.parametrize("score", [95, 10])\n'
    "def test_cases(score: int) -> None:\n    assert grade(score) in ('A', 'pass')\n\n\n"
    "def test_known_bug() -> None:\n"
    '    assert grade(91) == "B"\n'  # fails: still mapped
)


def _pr(tmp_path: Path, head_files: dict[str, str | None]) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": LIB_TEST}, "base")
    head = _commit(repo, head_files, "head")
    return repo, base, head


def _map(repo: Path, base: str, head: str, timeout: int = 300) -> covmap.CoverageMap:
    with open_context(repo, base, head) as ctx:
        return covmap.collect(ctx, timeout=timeout)


def _by_node(cmap: covmap.CoverageMap) -> dict[str, dict[str, list[int]]]:
    return {t.node_id: t.lines for t in cmap.tests}


# ── names and static rules (no tests run) ───────────────────────────────────────────


def test_node_ids_are_named_as_test_evidence_names_them() -> None:
    assert covmap.name_of("tests/test_a.py::test_x") == "test_x"
    assert covmap.name_of("tests/test_a.py::test_x[1-2]") == "test_x"
    assert covmap.name_of("tests/test_a.py::TestGrade::test_edges") == "TestGrade.test_edges"
    assert covmap.name_of("tests/test_a.py::TestA::TestB::test_y[a]") == "TestA.TestB.test_y"


def test_only_function_bodies_can_use_test_selection() -> None:
    body = mutation.function_body_lines(GRADE)
    assert {2, 9, 13, 14, 15, 19} <= body
    assert not body & {1, 5, 8, 12, 18}  # def lines, decorators, defaults, module code
    assert mutation.function_body_lines("def f(:\n") == set()


def test_records_from_the_test_process_are_checked(tmp_path: Path) -> None:
    """The plugin's output is written by the PR's process: Forge keeps only real repo
    files, sane line numbers, and merges a node id seen twice (a rerun plugin)."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("x = 1\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_mod.py").write_text("")
    python = standards.load("python").standards
    lines = {"pkg/mod.py": [3, 1, True, -2, "4", 2.0], "../escape.py": [1],
             "pkg/../../escape.py": [1], "/etc/passwd.py": [1], "tests/test_mod.py": [1],
             "pkg/missing.py": [1], "notes.txt": [1]}  # fmt: skip
    records: list[dict[str, Any]] = [
        {"test": "tests/test_mod.py::test_x", "outcome": "passed", "lines": lines},
        {"test": "tests/test_mod.py::test_x", "outcome": "failed", "spawned": True,
         "lines": {"pkg/mod.py": [7]}},
        {"test": "tests/test_mod.py::test_y", "outcome": "weird", "lines": "nope"},
    ]  # fmt: skip
    tests, shared = covmap.assemble(records, {"lines": {"pkg/mod.py": [1]}}, tmp_path, python)
    assert [(t.node_id, t.outcome, t.spawned, t.lines) for t in tests] == [
        ("tests/test_mod.py::test_x", "failed", True, {"pkg/mod.py": [1, 3, 7]}),
        ("tests/test_mod.py::test_y", "failed", False, {}),
    ]
    assert shared == {"pkg/mod.py": [1]}


# ── the map ─────────────────────────────────────────────────────────────────────────


def test_the_same_pr_gives_the_same_map_three_times(tmp_path: Path) -> None:
    """Verification: the same PR gives the same test-to-line map in 3 runs."""
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": GRADE_TEST})
    maps = [_map(repo, base, head) for _ in range(3)]
    first = maps[0]
    assert first.status == "measured", first.reason
    assert {m.fingerprint for m in maps} == {first.fingerprint}
    dumps = {json.dumps(m.model_dump(exclude={"seconds"}), sort_keys=True) for m in maps}
    assert len(dumps) == 1
    lines = _by_node(first)
    assert lines["tests/test_grade.py::test_edges"] == {"lib.py": [9, 13, 14, 15]}
    assert lines["tests/test_lib.py::test_add"] == {"lib.py": [2]}
    assert first.changed_lines == 17  # lines 3-19, as the canonical diff counts them
    assert first.changed_executed == 4  # 9, 13, 14 and 15: run by a test
    assert first.tracer in ("sys.monitoring", "settrace")
    assert first.python == f"{sys.version_info.major}.{sys.version_info.minor}"


def test_parametrized_cases_and_failing_tests_are_mapped(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": GRADE_TEST})
    cmap = _map(repo, base, head)
    tests = {t.node_id: t for t in cmap.tests}
    assert tests["tests/test_grade.py::test_cases[95]"].lines == {"lib.py": [9, 13, 14]}
    assert tests["tests/test_grade.py::test_cases[10]"].lines == {"lib.py": [9, 13, 15]}
    assert tests["tests/test_grade.py::test_cases[95]"].name == "test_cases"
    bug = tests["tests/test_grade.py::test_known_bug"]
    assert bug.outcome == "failed"
    assert bug.lines == {"lib.py": [9, 13, 14]}  # a failing test is still mapped
    assert {t.outcome for t in cmap.tests if t is not bug} == {"passed"}
    assert cmap.unmapped == []


def test_import_time_and_wide_fixture_lines_are_shared(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": GRADE_TEST})
    cmap = _map(repo, base, head)
    shared = cmap.shared["lib.py"]
    assert {1, 5, 8, 12, 18} <= set(shared)  # module code ran on import
    assert 9 in shared  # threshold() ran in the module-scoped fixture `limit`
    # ...and isn't charged to the test that happened to set the fixture up first
    assert _by_node(cmap)["tests/test_grade.py::test_limit"] == {}
    assert cmap.runs_outside_tests("lib.py", [9])
    assert not cmap.runs_outside_tests("lib.py", [14, 19])


def test_test_files_and_runner_config_are_left_out(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    conftest = "import pytest\n\n\n@pytest.fixture\ndef two() -> int:\n    return 2\n"
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": LIB_TEST,
                          "conftest.py": conftest}, "base")  # fmt: skip
    test = "from lib import add\n\n\ndef test_two(two: int) -> None:\n    assert add(two, 0) == 2\n"
    head = _commit(repo, {"tests/test_two.py": test, "helper_test.py": "X = 1\n"}, "head")
    cmap = _map(repo, base, head)
    files = {path for t in cmap.tests for path in t.lines} | set(cmap.shared)
    assert files == {"lib.py"}
    assert cmap.changed_lines == 0 and cmap.changed_executed == 0


def test_no_tests_is_none(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB}, "base")
    head = _commit(repo, {"lib.py": GRADE}, "head")
    cmap = _map(repo, base, head)
    assert cmap.status == "none"
    assert cmap.reason == "no tests ran"
    assert covmap.summary(cmap) == "not measured: no tests ran"
    assert cmap.changed_lines > 0 and cmap.changed_executed == 0


def test_other_languages_are_listed_as_not_measured(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"main.go": "package main\n", "lib.py": GRADE})
    cmap = _map(repo, base, head)
    assert cmap.not_measured == ["main.go"]
    assert cmap.status == "measured"


def test_a_test_that_starts_a_process_is_marked(tmp_path: Path) -> None:
    spawn = (
        "import subprocess\nimport sys\n\n\ndef test_in_child() -> None:\n"
        "    code = 'import lib; assert lib.grade(90) == \"A\"'\n"
        "    subprocess.run([sys.executable, '-c', code], check=True)\n"
    )
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_child.py": spawn})
    cmap = _map(repo, base, head)
    child = next(t for t in cmap.tests if t.name == "test_in_child")
    assert child.spawned
    assert child.lines == {}  # the child's lines aren't traced: that's why it's marked
    assert not cmap.spawned_outside_tests


def test_a_run_that_times_out_is_na_with_what_was_mapped(tmp_path: Path) -> None:
    slow = (
        "import time\nfrom lib import add\n\n\ndef test_a_quick() -> None:\n"
        "    assert add(1, 1) == 2\n\n\ndef test_b_slow() -> None:\n    time.sleep(120)\n"
    )
    repo, base, head = _pr(tmp_path, {"tests/test_slow.py": slow})
    cmap = _map(repo, base, head, timeout=25)
    assert cmap.status == "n/a", cmap.reason
    assert cmap.reason is not None and "timed out after 25s" in cmap.reason
    assert [t.node_id for t in cmap.tests if t.name == "test_a_quick"] == [
        "tests/test_slow.py::test_a_quick"
    ]


def test_settrace_fallback_gives_the_same_lines(tmp_path: Path) -> None:
    """Pythons before 3.12 have no sys.monitoring; the fallback must agree with it."""
    project = tmp_path / "project"
    (project / "tests").mkdir(parents=True)
    # a lambda called from a test, away from the line that defines it
    (project / "lib.py").write_text(GRADE + '\n\nHANDLERS = {"neg": lambda x: -x}\n')
    neg = "\n\ndef test_neg() -> None:\n    assert lib.HANDLERS['neg'](2) == -2\n"
    (project / "tests" / "test_grade.py").write_text(GRADE_TEST + neg)
    plugin = covmap.install_plugin(tmp_path)
    records: dict[str, tuple[list[dict[str, Any]], Any]] = {}
    for tracer in ("", "settrace"):
        out = tmp_path / f"out-{tracer or 'default'}.jsonl"
        env = {**os.environ, **covmap.plugin_env(plugin, out, root=project),
               "FORGE_COVMAP_TRACER": tracer}  # fmt: skip
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                       cwd=project, env=env, capture_output=True, check=False)  # fmt: skip
        tests, session = covmap.read_records(out)
        assert session is not None
        records[session["tracer"]] = (tests, session["lines"])
    assert set(records) == {"sys.monitoring", "settrace"}
    assert records["sys.monitoring"] == records["settrace"]
    by_test = {r["test"]: r["lines"] for r in records["settrace"][0]}
    assert by_test["tests/test_grade.py::test_neg"]["lib.py"] == [22]


def test_a_replaced_settrace_tracer_is_reported(tmp_path: Path) -> None:
    """Another tool taking sys.settrace (pytest-cov before 3.12) would hide lines."""
    project = tmp_path / "project"
    (project / "tests").mkdir(parents=True)
    (project / "lib.py").write_text(LIB)
    thief = "import sys\n\nfrom lib import add\n\n\ndef test_thief() -> None:\n"
    thief += "    sys.settrace(None)\n    assert add(1, 1) == 2\n\n\ndef test_after() -> None:\n"
    thief += "    assert add(2, 2) == 4\n"
    (project / "tests" / "test_thief.py").write_text(thief)
    out = tmp_path / "out.jsonl"
    env = {**os.environ, **covmap.plugin_env(covmap.install_plugin(tmp_path), out, root=project),
           "FORGE_COVMAP_TRACER": "settrace"}  # fmt: skip
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                   cwd=project, env=env, capture_output=True, check=False)  # fmt: skip
    _, session = covmap.read_records(out)
    assert session is not None and session["lost"] is True


# ── the evidence file and the CLI ───────────────────────────────────────────────────


def test_the_map_file_is_sealed(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": GRADE_TEST})
    out = tmp_path / "coverage-map.json"
    code = cli.main(["coverage-map", "--repo", str(repo), "--base", base, "--head", head,
                     "--out", str(out), "--allow-exec", "--overhead"])  # fmt: skip
    assert code == 0
    cmap = covmap.load(out)
    assert cmap.status == "measured"
    assert cmap.baseline_seconds is not None and cmap.overhead() is not None
    data = json.loads(out.read_text())
    data["seconds"], data["baseline_seconds"] = 999.0, 1.0  # timings aren't its identity
    out.write_text(json.dumps(data))
    assert covmap.load(out).fingerprint == cmap.fingerprint
    data["tests"][0]["lines"] = {"lib.py": [1]}
    out.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="fingerprint"):
        covmap.load(out)


def test_coverage_map_needs_allow_exec(tmp_path: Path) -> None:
    out = tmp_path / "m.json"
    assert cli.main(["coverage-map", "--base", "HEAD", "--out", str(out)]) == 2
    assert not out.exists()


# ── forge mutate with the map ───────────────────────────────────────────────────────


def _mutate(
    repo: Path,
    base: str,
    head: str,
    selection: mutation.Selection,
    given: covmap.CoverageMap | None = None,
) -> mutation.MutationEvidence:
    with open_context(repo, base, head) as ctx:
        return mutation.collect(ctx, timeout=300, mutant_timeout=60, selection=selection,
                                coverage_map=given)  # fmt: skip


def _verdicts(evidence: mutation.MutationEvidence) -> list[tuple[str, str, list[str]]]:
    return [(m.key, m.outcome, m.killed_by) for m in evidence.mutants]


def test_mutate_with_the_map_gives_the_same_verdicts_as_the_whole_suite(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": GRADE_TEST})
    full = _mutate(repo, base, head, "full")
    mapped = _mutate(repo, base, head, "coverage")
    assert full.status == mapped.status == "measured", (full.reason, mapped.reason)
    assert _verdicts(mapped) == _verdicts(full)
    assert mapped.fingerprint == full.fingerprint  # how tests were picked isn't evidence
    assert (full.test_selection, mapped.test_selection) == ("full", "coverage")
    assert mapped.selection_reason is None and mapped.coverage_map
    runs = {m.line: m.tests_run for m in mapped.mutants}
    assert runs[5] is None  # DEBUG = False runs on import: the whole suite
    assert runs[9] is None  # threshold() ran in a module-scoped fixture: the whole suite
    assert runs[13] == 4  # test_edges, both test_cases and test_known_bug execute it
    assert runs[19] == 0  # no test executes `unused`: nothing runs, it survives
    outcomes = {m.line: m.outcome for m in mapped.mutants}
    assert outcomes[5] == "killed" and outcomes[9] == "killed" and outcomes[19] == "survived"
    assert all(m.tests_run is None for m in full.mutants)
    assert "no test executes this line" in mutation.markdown(mapped)
    assert "per-test coverage map" in mutation.markdown(mapped)


def test_a_given_map_is_used_and_one_for_another_head_is_not(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": GRADE_TEST})
    cmap = _map(repo, base, head)
    given = _mutate(repo, base, head, "coverage", cmap)
    assert given.test_selection == "coverage"
    assert given.coverage_map == cmap.fingerprint
    stale = cmap.model_copy(update={"head": "0" * 40})
    other = _mutate(repo, base, head, "coverage", stale)
    assert other.test_selection == "full"
    assert other.selection_reason is not None and "not this head" in other.selection_reason
    assert _verdicts(other) == _verdicts(given)


def test_tests_that_start_a_process_always_run(tmp_path: Path) -> None:
    """A mutant only a child process catches: the spawning test is always selected."""
    spawn = (
        "import subprocess\nimport sys\n\n\ndef test_in_child() -> None:\n"
        '    code = \'import lib; assert lib.grade(90) == "A"; assert lib.grade(89) == "pass"\'\n'
        "    subprocess.run([sys.executable, '-c', code], check=True)\n"
    )
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_child.py": spawn})
    full = _mutate(repo, base, head, "full")
    mapped = _mutate(repo, base, head, "coverage")
    assert mapped.test_selection == "coverage"
    assert _verdicts(mapped) == _verdicts(full)
    boundary = next(m for m in mapped.mutants if m.line == 13)
    assert boundary.outcome == "killed" and boundary.killed_by == ["test_in_child"]


def test_a_process_started_outside_tests_means_the_whole_suite(tmp_path: Path) -> None:
    server = (
        "import subprocess\nimport sys\n\nimport pytest\n\nfrom lib import grade\n\n\n"
        '@pytest.fixture(scope="session", autouse=True)\n'
        "def server() -> None:\n"
        "    subprocess.run([sys.executable, '-c', 'pass'], check=True)\n\n\n"
        'def test_a() -> None:\n    assert grade(95) == "A"\n'
    )
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_server.py": server})
    cmap = _map(repo, base, head)
    assert cmap.spawned_outside_tests
    mapped = _mutate(repo, base, head, "coverage")
    assert mapped.test_selection == "full"
    assert mapped.selection_reason is not None and "outside any test" in mapped.selection_reason
    assert all(m.tests_run is None for m in mapped.mutants)


@pytest.mark.skipif(not _can_sandbox(), reason="needs passwordless sudo")
def test_the_map_and_selection_work_as_the_sandbox_user(tmp_path: Path) -> None:
    user = "forge-sandbox-test"
    subprocess.run(["sudo", "-n", "useradd", "-M", user], capture_output=True, check=False)
    tmp_path.chmod(0o755)
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": GRADE_TEST})
    with open_context(repo, base, head) as ctx:
        cmap = covmap.collect(ctx, sandbox_user=user, timeout=300)
        sandboxed = mutation.collect(ctx, sandbox_user=user, timeout=300, mutant_timeout=60)
    assert cmap.isolation == "user"
    assert cmap.status == "measured", cmap.reason
    assert cmap.fingerprint != _map(repo, base, head).fingerprint  # isolation is recorded
    assert _by_node(cmap) == _by_node(_map(repo, base, head))
    assert sandboxed.test_selection == "coverage", sandboxed.selection_reason
    assert _verdicts(sandboxed) == _verdicts(_mutate(repo, base, head, "full"))
