"""Go checks skip the files the go tool itself ignores: ``testdata`` fixtures and ``.``/``_``
directories and files (``go help packages``)."""

import shutil
from pathlib import Path

import pytest

from forge import compliance
from forge.compliance import LanguageResult, Verdict
from forge.runners.go import GoRunner, ignored_by_go
from forge.standards import load
from tests.test_compliance import _commit as _commit_msg
from tests.test_compliance import _repo

GO_MOD = "module example.com/m\n\ngo 1.22\n"
needs_go = pytest.mark.skipif(shutil.which("go") is None, reason="go is not installed")

# An analysistest-style fixture: GOPATH layout, importing its sibling by its GOPATH name.
# `go build ./...` never builds it; naming its directory makes go fail to find package b.
FIXTURE_A = 'package a\n\nimport "b"\n\nfunc F() int { return b.G() }\n'
FIXTURE_B = "package b\n\nfunc G() int { return 1 }\n"
UNFORMATTED = "package golden\n\nfunc  G( ) int {\nreturn 1\n}\n"


def _commit(repo: Path, files: dict[str, str | None]) -> str:
    return _commit_msg(repo, files, "change")


def _go(verdict: Verdict) -> LanguageResult:
    return next(r for r in verdict.languages if r.language == "go")


def _findings(verdict: Verdict) -> list[tuple[str, str]]:
    return sorted((s.finding.code, s.finding.path) for s in _go(verdict).new)


def test_which_paths_the_go_tool_ignores(tmp_path: Path) -> None:
    (tmp_path / "go.mod").write_text(GO_MOD)
    (tmp_path / "_tools").mkdir()
    (tmp_path / "_tools" / "go.mod").write_text("module example.com/tools\n\ngo 1.22\n")
    ignored = [
        "testdata/src/a/a.go",
        "pkg/x/testdata/fixture.go",
        "_tools/testdata/f.go",
        "_examples/main.go",
        "pkg/.cache/gen.go",
        "pkg/_scratch.go",
    ]
    checked = ["m.go", "pkg/x/x.go", "pkg/x/x_test.go", "testdatum/t.go", "_tools/main.go"]
    assert [p for p in ignored if not ignored_by_go(tmp_path, p)] == []
    assert [p for p in checked if ignored_by_go(tmp_path, p)] == []


def test_only_ignored_files_changed_runs_nothing(tmp_path: Path) -> None:
    # Works without go installed: there is nothing for go to look at, so nothing fails to run.
    (tmp_path / "go.mod").write_text(GO_MOD)
    std = load("go").standards
    result = GoRunner().run(
        tmp_path, ["testdata/src/a/a.go", "_examples/main.go"], std, tmp_path / "work"
    )
    assert result.findings == []
    assert result.checks_run == []
    assert result.checks_failed_to_run == {}


@needs_go
def test_analysistest_fixtures_are_not_built(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"go.mod": GO_MOD, "m.go": "package m\n\nfunc M() int { return 1 }\n"})
    head = _commit(
        repo,
        {"testdata/src/a/a.go": FIXTURE_A, "testdata/src/b/b.go": FIXTURE_B},
    )
    verdict = compliance.check(repo, base, head)
    assert _findings(verdict) == []
    assert _go(verdict).score == 100


@needs_go
def test_unformatted_golden_files_are_not_format_findings(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"go.mod": GO_MOD, "m.go": "package m\n\nfunc M() int { return 1 }\n"})
    head = _commit(repo, {"fmtx/testdata/golden.go": UNFORMATTED, "_scratch/try.go": UNFORMATTED})
    verdict = compliance.check(repo, base, head)
    assert _findings(verdict) == []


@needs_go
def test_code_the_go_tool_builds_is_still_checked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"go.mod": GO_MOD, "m.go": "package m\n\nfunc M() int { return 1 }\n"})
    head = _commit(
        repo,
        {
            "testdata/src/a/a.go": FIXTURE_A,
            "c.go": "package m\n\nfunc C() int { return undefined }\n",
        },
    )
    verdict = compliance.check(repo, base, head)
    assert _findings(verdict) == [("compile-error", "c.go")]
    assert {"typecheck", "lint", "format"} <= set(_go(verdict).checks_run)
