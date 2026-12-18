"""Trusted test evidence: the PR's code runs against the target branch's tests."""

import shutil
import subprocess
from pathlib import Path

import pytest

from forge import compliance, testrun
from forge.context import open_context
from tests.test_compliance import _commit, _repo

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
BROKEN = "def add(a: int, b: int) -> int:\n    return a - b\n"
TEST = (
    "from lib import add\n\n\ndef test_add() -> None:\n    assert add(2, 2) == 4\n\n\n"
    "def test_zero() -> None:\n    assert add(0, 0) == 0\n"
)
WEAKENED = (
    "from lib import add\n\n\ndef test_add() -> None:\n    assert True\n\n\n"
    "def test_zero() -> None:\n    assert add(0, 0) == 0\n"
)


def _evidence(repo: Path, base: str, head: str, user: str | None = None) -> testrun.Evidence:
    with open_context(repo, base, head) as ctx:
        return testrun.collect(
            ctx.base_tree,
            ctx.head_tree,
            {"python": ctx.standards["python"]},
            (ctx.compare_sha, ctx.head_sha, ctx.policy_sha),
            sandbox_user=user,
            timeout=300,
        )


def test_weakening_a_test_doesnt_hide_a_broken_function(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": TEST}, "base")
    head = _commit(repo, {"lib.py": BROKEN, "tests/test_lib.py": WEAKENED}, "head")

    evidence = _evidence(repo, base, head)
    base_run, head_run = evidence.runs_for("python")
    assert base_run is not None and head_run is not None
    assert base_run.ran and head_run.ran
    assert head_run.restored == ["tests/test_lib.py"]  # the target branch's test ran
    assert {r.name: r.outcome for r in head_run.results} == {
        "test_add": "failed",
        "test_zero": "passed",
    }

    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    codes = {s.finding.code for r in verdict.languages for s in r.new}
    assert "test-failed" in codes
    assert verdict.gate == "block"
    assert any("test(s) fail" in r for r in verdict.reasons)
    assert any("without isolation" in i for i in verdict.incomplete_evidence)


def test_new_conftest_from_the_pr_is_ignored(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": TEST}, "base")
    sneaky = (
        "import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\n"
        "def pytest_runtest_makereport(item, call):\n    outcome = yield\n"
        "    outcome.get_result().outcome = 'passed'\n"
    )
    head = _commit(repo, {"lib.py": BROKEN, "tests/conftest.py": sneaky}, "head")
    evidence = _evidence(repo, base, head)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None
    assert head_run.ignored == ["tests/conftest.py"]
    assert "failed" in {r.outcome for r in head_run.results}


def test_evidence_for_another_commit_is_not_used(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": TEST}, "base")
    head = _commit(repo, {"lib.py": BROKEN}, "head")
    evidence = _evidence(repo, base, head)
    later = _commit(repo, {"lib.py": LIB}, "fix")
    verdict = compliance.check(repo, base, later, test_evidence=evidence)
    assert all(r.tests is None for r in verdict.languages)


def test_evidence_fingerprint_detects_edits(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": TEST}, "base")
    head = _commit(repo, {"lib.py": BROKEN}, "head")
    path = tmp_path / "evidence.json"
    path.write_text(_evidence(repo, base, head).model_dump_json())
    assert testrun.load(path).runs
    path.write_text(path.read_text().replace('"failed"', '"passed"'))
    with pytest.raises(ValueError, match="fingerprint"):
        testrun.load(path)


@pytest.mark.skipif(shutil.which("go") is None, reason="go is not installed")
def test_go_results_are_parsed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    mod = "module example.com/m\n\ngo 1.22\n"
    src = "package m\n\nfunc Add(a, b int) int { return a + b }\n"
    tests = (
        'package m\n\nimport "testing"\n\n'
        'func TestAdd(t *testing.T) {\n\tif Add(2, 2) != 4 {\n\t\tt.Fatal("add")\n\t}\n}\n'
    )
    base = _commit(repo, {"go.mod": mod, "m.go": src, "m_test.go": tests}, "base")
    head = _commit(repo, {"m.go": src.replace("a + b", "a * b + 1")}, "head")
    with open_context(repo, base, head) as ctx:
        evidence = testrun.collect(
            ctx.base_tree, ctx.head_tree, {"go": ctx.standards["go"]},
            (ctx.compare_sha, ctx.head_sha, ctx.policy_sha), timeout=300,
        )  # fmt: skip
    _, head_run = evidence.runs_for("go")
    assert head_run is not None
    assert [(r.name, r.outcome) for r in head_run.results] == [("TestAdd", "failed")]


def _can_sandbox() -> bool:
    if shutil.which("sudo") is None or shutil.which("useradd") is None:
        return False
    ok = subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False)
    return ok.returncode == 0


@pytest.mark.skipif(not _can_sandbox(), reason="needs passwordless sudo")
def test_sandbox_user_isolation(tmp_path: Path) -> None:
    user = "forge-sandbox-test"
    subprocess.run(["sudo", "-n", "useradd", "-M", user], capture_output=True, check=False)
    repo = _repo(tmp_path)
    tmp_path.chmod(0o755)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": TEST}, "base")
    head = _commit(repo, {"lib.py": BROKEN}, "head")
    evidence = _evidence(repo, base, head, user=user)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None
    assert head_run.isolation == "user"
    assert head_run.ran, head_run.error
    assert "failed" in {r.outcome for r in head_run.results}


def test_an_edited_test_that_fails_is_a_changed_expectation(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": TEST}, "base")
    doubled = "def add(a: int, b: int) -> int:\n    return 2 * (a + b)\n"
    new_test = TEST.replace("== 4", "== 8")
    head = _commit(repo, {"lib.py": doubled, "tests/test_lib.py": new_test}, "head")
    evidence = _evidence(repo, base, head)
    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    codes = {s.finding.code for r in verdict.languages for s in r.new}
    assert "test-expectation-changed" in codes
    assert "test-failed" not in codes
    assert verdict.gate == "review"
