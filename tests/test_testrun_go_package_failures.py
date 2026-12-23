"""A Go package that fails without a failing test is a failed result, not a gap.

``go test -json`` reports a package whose test binary doesn't build, whose setup fails, or
whose binary exits non-zero after its tests passed, with a ``fail`` event that has no
``Test``. Before, the reader skipped every event without a ``Test``, so such a package
vanished from the results.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Literal

import pytest

from forge import compliance, testrun

PKG = "example.com/m"
Event = dict[str, object]


def _report(path: Path, events: list[Event], extra: str = "") -> Path:
    file = path / "go.json"
    file.write_text("\n".join(json.dumps(e) for e in events) + "\n" + extra)
    return file


def _test(package: str, test: str, action: str) -> list[Event]:
    return [
        {"Action": "run", "Package": package, "Test": test},
        {"Action": action, "Package": package, "Test": test, "Elapsed": 0},
    ]


OK: list[Event] = [
    *_test(f"{PKG}/ok", "TestOne", "pass"),
    {"Action": "pass", "Package": f"{PKG}/ok"},
]
# Go 1.24 and later: the build failure is named on the package's fail event.
BUILD_FAILED: list[Event] = [
    {"ImportPath": f"{PKG}/broken [{PKG}/broken.test]", "Action": "build-fail"},
    {"Action": "start", "Package": f"{PKG}/broken"},
    {"Action": "fail", "Package": f"{PKG}/broken", "FailedBuild": f"{PKG}/broken"},
]
# Older Go: only an output line says why.
OLD_BUILD_FAILED: list[Event] = [
    {"Action": "output", "Package": f"{PKG}/broken", "Output": "FAIL\tbroken [build failed]\n"},
    {"Action": "fail", "Package": f"{PKG}/broken", "Elapsed": 0},
]


def _names(results: list[testrun.TestOutcome]) -> dict[str, str]:
    return {r.name: r.outcome for r in results}


@pytest.mark.parametrize("broken", [BUILD_FAILED, OLD_BUILD_FAILED], ids=["new-go", "old-go"])
def test_a_package_that_fails_to_build_is_a_failed_result(
    tmp_path: Path, broken: list[Event]
) -> None:
    _report(tmp_path, [*OK, *broken])
    results = testrun.parse("go-test", tmp_path)
    assert _names(results) == {"TestOne": "passed", f"package {PKG}/broken": "failed"}


def test_a_package_that_fails_after_its_tests_pass_is_a_failed_result(tmp_path: Path) -> None:
    leak: list[Event] = [
        *_test(f"{PKG}/leak", "TestFine", "pass"),
        {"Action": "fail", "Package": f"{PKG}/leak"},
    ]
    _report(tmp_path, [*OK, *leak])
    assert _names(testrun.parse("go-test", tmp_path)) == {
        "TestFine": "passed",
        "TestOne": "passed",
        f"package {PKG}/leak": "failed",
    }


def test_a_package_with_a_failing_test_adds_no_package_result(tmp_path: Path) -> None:
    bad: list[Event] = [
        *_test(f"{PKG}/bad", "TestBad", "fail"),
        {"Action": "fail", "Package": f"{PKG}/bad"},
    ]
    sub: list[Event] = [
        *_test(f"{PKG}/sub", "TestParent/case", "fail"),
        {"Action": "fail", "Package": f"{PKG}/sub"},
    ]
    _report(tmp_path, [*OK, *bad, *sub])
    assert _names(testrun.parse("go-test", tmp_path)) == {"TestBad": "failed", "TestOne": "passed"}


def test_a_run_with_no_test_results_stays_empty(tmp_path: Path) -> None:
    _report(tmp_path, BUILD_FAILED)
    assert testrun.parse("go-test", tmp_path) == []


def test_unreadable_lines_and_events_without_a_package_are_skipped(tmp_path: Path) -> None:
    _report(tmp_path, [*OK, {"Action": "fail"}, *BUILD_FAILED], extra="not json\n")
    assert _names(testrun.parse("go-test", tmp_path)) == {
        "TestOne": "passed",
        f"package {PKG}/broken": "failed",
    }


def test_the_exit_status_now_agrees_with_the_report(tmp_path: Path) -> None:
    _report(tmp_path, [*OK, *BUILD_FAILED])
    run = testrun.Run(language="go", tree="head", tool="go-test", commands=[],
                      isolation="user", ran=False, exit_code=1)  # fmt: skip
    testrun.read_report(run, "go-test", tmp_path)
    assert run.ran
    assert [p.code for p in run.problems] == []


def _run(
    tmp_path: Path, which: Literal["base", "head"], events: list[Event], code: int
) -> testrun.Run:
    report = tmp_path / f"go-{which}-report"
    report.mkdir()
    _report(report, events)
    run = testrun.Run(language="go", tree=which, tool="go-test", commands=[],
                      isolation="user", ran=False, exit_code=code)  # fmt: skip
    testrun.read_report(run, "go-test", report)
    return run


def test_compliance_charges_a_package_the_pr_broke(tmp_path: Path) -> None:
    broken_before: list[Event] = [*_test(f"{PKG}/broken", "TestTwo", "pass")]
    base = _run(tmp_path, "base", [*OK, *broken_before], code=0)
    head = _run(tmp_path, "head", [*OK, *BUILD_FAILED], code=1)
    evidence = testrun.Evidence(base="b", head="h", policy_revision="p", runs=[base, head])
    out = compliance.LanguageResult(language="go", status="scored")
    findings = compliance._test_findings("go", evidence, out, set())
    codes = sorted((f.code, f.snippet) for f in findings)
    assert codes == [("test-failed", f"package {PKG}/broken"), ("test-not-run", "TestTwo")]
    assert out.check_errors == []


def test_a_package_broken_at_both_trees_is_not_charged(tmp_path: Path) -> None:
    base = _run(tmp_path, "base", [*OK, *BUILD_FAILED], code=1)
    head = _run(tmp_path, "head", [*OK, *BUILD_FAILED], code=1)
    evidence = testrun.Evidence(base="b", head="h", policy_revision="p", runs=[base, head])
    out = compliance.LanguageResult(language="go", status="scored")
    assert compliance._test_findings("go", evidence, out, set()) == []
    assert out.check_errors == []


GO_MOD = "module example.com/m\n\ngo 1.21\n"
FILES = {
    "go.mod": GO_MOD,
    "ok/ok.go": "package ok\n\nfunc One() int { return 1 }\n",
    "ok/ok_test.go": (
        'package ok\n\nimport "testing"\n\nfunc TestOne(t *testing.T) {\n'
        '\tif One() != 1 {\n\t\tt.Fatal("bad")\n\t}\n}\n'
    ),
    "broken/b.go": 'package broken\n\nfunc Two() int { return "x" }\n',
    "broken/b_test.go": (
        'package broken\n\nimport "testing"\n\nfunc TestTwo(t *testing.T) { _ = Two() }\n'
    ),
    "leak/l.go": "package leak\n",
    "leak/l_test.go": (
        'package leak\n\nimport (\n\t"os"\n\t"testing"\n)\n\n'
        "func TestFine(t *testing.T) {}\n\n"
        "func TestMain(m *testing.M) {\n\tm.Run()\n\tos.Exit(1)\n}\n"
    ),
}


@pytest.mark.skipif(shutil.which("go") is None, reason="go is not installed")
def test_a_real_go_test_report(tmp_path: Path) -> None:
    module = tmp_path / "module"
    for name, text in FILES.items():
        (module / name).parent.mkdir(parents=True, exist_ok=True)
        (module / name).write_text(text)
    report = tmp_path / "report"
    report.mkdir()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path / "home"),
        "GOCACHE": str(tmp_path / "cache"),
        "GOPATH": str(tmp_path / "gopath"),
        "GOPROXY": "off",
        "GOTOOLCHAIN": "local",
        "GOFLAGS": "-mod=mod",
    }
    with (report / "go.json").open("w") as out:
        done = subprocess.run(["go", "test", "-count=1", "-json", "./..."], cwd=module,
                              env=env, stdout=out, check=False, timeout=600)  # fmt: skip
    assert done.returncode == 1
    assert _names(testrun.parse("go-test", report)) == {
        "TestFine": "passed",
        "TestOne": "passed",
        f"package {PKG}/broken": "failed",
        f"package {PKG}/leak": "failed",
    }
