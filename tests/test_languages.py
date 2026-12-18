"""Compliance for Go, Rust, TypeScript and C++: checks, rules and test integrity.

Tests that need a toolchain are skipped when it isn't installed; the static parts (test
integrity, rule checks) always run.
"""

import shutil
from pathlib import Path

import pytest

from forge import compliance
from forge.compliance import Verdict
from tests.test_compliance import _commit as _commit_msg
from tests.test_compliance import _repo


def _commit(repo: Path, files: dict[str, str | None], message: str = "change") -> str:
    return _commit_msg(repo, files, message)


GO_MOD = "module example.com/m\n\ngo 1.22\n"
needs_go = pytest.mark.skipif(shutil.which("go") is None, reason="go is not installed")
needs_cargo = pytest.mark.skipif(shutil.which("cargo") is None, reason="cargo is not installed")
needs_clang = pytest.mark.skipif(
    shutil.which("clang++") is None and shutil.which("clang++-18") is None,
    reason="clang is not installed",
)
needs_npm = pytest.mark.skipif(shutil.which("npm") is None, reason="npm is not installed")


def _codes(verdict: Verdict, language: str) -> list[str]:
    result = next(r for r in verdict.languages if r.language == language)
    return sorted(s.finding.code for s in result.new)


def _lang(verdict: Verdict, language: str) -> compliance.LanguageResult:
    return next(r for r in verdict.languages if r.language == language)


# ── Go ──────────────────────────────────────────────────────────────────────────────


@needs_go
def test_go_build_vet_and_format_findings_are_new_only(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"go.mod": GO_MOD, "a.go": "package m\n\nfunc A() int { return 1 }\n"})
    head = _commit(
        repo,
        {
            "b.go": 'package m\n\nimport "fmt"\n\nfunc B() {\nfmt.Printf("%d", "x")\n}\n',
            "c.go": "package m\n\nfunc C() int { return undefined }\n",
        },
    )
    verdict = compliance.check(repo, base, head)
    go = _lang(verdict, "go")
    assert {"typecheck", "lint", "format"} <= set(go.checks_run)
    codes = _codes(verdict, "go")
    assert "compile-error" in codes
    assert "format" in codes  # b.go isn't gofmt-formatted
    assert verdict.gate == "review" or verdict.gate == "block"


@needs_go
def test_go_rule_banned_call_in_library(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"go.mod": GO_MOD, "pkg/a/a.go": "package a\n"})
    head = _commit(repo, {"pkg/a/a.go": 'package a\n\nfunc A() {\n\tpanic("no")\n}\n'})
    verdict = compliance.check(repo, base, head)
    assert "go.no-panic-in-library" in _codes(verdict, "go")


def test_go_test_removed_and_skipped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    tests_base = (
        'package m\n\nimport "testing"\n\n'
        'func TestA(t *testing.T) {\n\tif 1 != 1 {\n\t\tt.Fatal("x")\n\t}\n}\n\n'
        'func TestB(t *testing.T) {\n\tif 2 != 2 {\n\t\tt.Errorf("y")\n\t}\n}\n'
    )
    tests_head = (
        'package m\n\nimport "testing"\n\n'
        'func TestA(t *testing.T) {\n\tt.Skip("later")\n\tif 1 != 1 {\n\t\tt.Fatal("x")\n\t}\n}\n'
    )
    base = _commit(repo, {"go.mod": GO_MOD, "m_test.go": tests_base})
    head = _commit(repo, {"m_test.go": tests_head})
    verdict = compliance.check(repo, base, head)
    codes = _codes(verdict, "go")
    assert "test-removed" in codes
    assert "test-skipped" in codes
    assert any("test(s) removed, skipped or weakened" in r for r in verdict.reasons)


# ── Rust ────────────────────────────────────────────────────────────────────────────

CARGO = '[package]\nname = "m"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n'


def test_rust_without_exec_needs_the_sandbox_and_still_checks_tests(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "Cargo.toml": CARGO,
            "Cargo.lock": "version = 3\n",
            "src/lib.rs": (
                "pub fn add(a: i32, b: i32) -> i32 { a + b }\n\n#[cfg(test)]\nmod tests {\n"
                "    use super::*;\n    #[test]\n    fn adds() { assert_eq!(add(1, 2), 3); }\n}\n"
            ),
        },
    )
    head = _commit(
        repo,
        {
            "src/lib.rs": (
                "pub fn add(a: i32, b: i32) -> i32 { a + b }\n\n#[cfg(test)]\nmod tests {\n"
                "    #[test]\n    fn adds() { assert!(true); }\n}\n"
            )
        },
    )
    verdict = compliance.check(repo, base, head)
    rust = _lang(verdict, "rust")
    assert set(rust.checks_need_sandbox) == {"lint", "typecheck"}
    assert any("--allow-exec" in i for i in verdict.incomplete_evidence)
    codes = _codes(verdict, "rust")
    assert "assertion-trivial" in codes


@needs_cargo
def test_rust_clippy_runs_with_allow_exec(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    lib = "pub fn first(v: &[i32]) -> i32 { *v.first().unwrap() }\n"
    base = _commit(repo, {"Cargo.toml": CARGO, "src/lib.rs": "pub fn x() {}\n"})
    head = _commit(repo, {"src/lib.rs": lib})
    verdict = compliance.check(repo, base, head, allow_exec=True)
    rust = _lang(verdict, "rust")
    if rust.check_errors:
        pytest.skip(f"cargo could not run here: {rust.check_errors}")
    assert "rs.no-unwrap-in-library" in {s.finding.rule_id for s in rust.new}


# ── TypeScript ──────────────────────────────────────────────────────────────────────


def test_typescript_trivial_and_assertion_free_tests(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {"a.test.ts": "it('adds', () => {\n  expect(1 + 1).toBe(2);\n});\n"},
    )
    head = _commit(
        repo,
        {
            "a.test.ts": (
                "it('adds', () => {\n  expect(true).toBe(true);\n});\n\n"
                "it('new', () => {\n  const x = 1;\n});\n"
            )
        },
    )
    verdict = compliance.check(repo, base, head)
    codes = _codes(verdict, "typescript")
    assert "test-without-assertions" in codes
    assert "assertion-trivial" in codes


@needs_npm
def test_typescript_tsc_and_eslint(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    tsconfig = '{"compilerOptions": {"strict": true, "target": "es2022", "module": "esnext"}}\n'
    base = _commit(repo, {"tsconfig.json": tsconfig, "src/a.ts": "export const a = 1;\n"})
    head = _commit(
        repo,
        {
            "src/b.ts": (
                "export function b(x: any): number {\n  const n: number = 'x';\n  return n;\n}\n"
            )
        },
    )
    verdict = compliance.check(repo, base, head)
    ts = _lang(verdict, "typescript")
    if ts.check_errors:
        pytest.skip(f"the Node toolchain could not be installed here: {ts.check_errors}")
    codes = _codes(verdict, "typescript")
    assert "TS2322" in codes
    assert "ts.no-explicit-any" in {s.finding.rule_id for s in ts.new}


# ── C++ ─────────────────────────────────────────────────────────────────────────────


@needs_clang
def test_cpp_compile_error_and_banned_call(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/a.cpp": "int a() { return 1; }\n"})
    head = _commit(
        repo,
        {
            "src/b.cpp": (
                "#include <cstdlib>\nint b() {\n  void* p = malloc(4);\n  free(p);\n"
                "  return undefined_name;\n}\n"
            )
        },
    )
    verdict = compliance.check(repo, base, head)
    cpp = _lang(verdict, "cpp")
    assert "typecheck" in cpp.checks_run
    codes = _codes(verdict, "cpp")
    assert "compile-error" in codes
    assert "cpp.no-raw-malloc" in {s.finding.rule_id for s in cpp.new}


def test_cpp_gtest_disabled_counts_as_skipped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"tests/a_test.cc": "TEST(A, Works) {\n  EXPECT_EQ(f(), 2);\n}\n"})
    head = _commit(
        repo, {"tests/a_test.cc": "TEST(A, DISABLED_Works) {\n  EXPECT_EQ(f(), 2);\n}\n"}
    )
    verdict = compliance.check(repo, base, head)
    codes = _codes(verdict, "cpp")
    assert "test-skipped" in codes or "test-removed" in codes


# ── test bypass ─────────────────────────────────────────────────────────────────────

CI_BASE = """name: ci
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - run: pytest -q
      - run: go test ./...
"""


def test_ci_bypass_blocks_unless_declared(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {".github/workflows/ci.yml": CI_BASE, "a.py": "x = 1\n"})
    ci_head = CI_BASE.replace("pytest -q", "pytest -q || true").replace(
        "      - run: go test ./...\n", ""
    )
    head = _commit(repo, {".github/workflows/ci.yml": ci_head})
    verdict = compliance.check(repo, base, head)
    codes = sorted(s.finding.code for s in verdict.test_bypass)
    assert codes == ["ci-test-ignored", "ci-test-removed"]
    assert verdict.gate == "block"
    assert verdict.score == 60

    declared = _commit(
        repo,
        {"a.py": "x = 2\n"},
        "Retire the Go suite\n\nForge-Test-Change: Go code moved to another repo",
    )
    verdict = compliance.check(repo, base, declared)
    assert verdict.gate == "review"
    assert verdict.test_changes_declared == ["Go code moved to another repo"]


def test_coverage_threshold_and_runner_exclusions(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "pyproject.toml": "[tool.coverage.report]\nfail_under = 90\n",
            "jest.config.js": "module.exports = { coverageThreshold: {} };\n",
            "m_test.go": "package m\n",
            "go.mod": GO_MOD,
        },
    )
    head = _commit(
        repo,
        {
            "pyproject.toml": (
                "[tool.coverage.report]\nfail_under = 70\n\n[tool.pytest.ini_options]\n"
                'addopts = "--ignore=tests/slow"\n'
            ),
            "jest.config.js": (
                "module.exports = { coverageThreshold: {}, testPathIgnorePatterns: ['x'] };\n"
            ),
            "m_test.go": "//go:build never\n\npackage m\n",
        },
    )
    verdict = compliance.check(repo, base, head)
    codes = sorted({s.finding.code for s in verdict.test_bypass})
    assert codes == [
        "build-tag-hides-tests",
        "coverage-threshold-lowered",
        "runner-excludes-tests",
    ]


def test_unrelated_workflow_changes_are_not_bypass(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    lint = "jobs:\n  lint:\n    steps:\n      - run: ruff check .\n"
    base = _commit(repo, {".github/workflows/lint.yml": lint})
    head = _commit(
        repo,
        {".github/workflows/lint.yml": lint + "        continue-on-error: true\n"},
    )
    verdict = compliance.check(repo, base, head)
    assert verdict.test_bypass == []


def test_rules_forge_cannot_check_are_listed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"go.mod": GO_MOD, "m_test.go": "package m\n"})
    head = _commit(repo, {"m_test.go": "package m\n\n// more\n"})
    verdict = compliance.check(repo, base, head)
    assert "go.race-free" in _lang(verdict, "go").rules_not_enforced


def test_a_workflow_that_could_fake_the_gate_is_blocked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.py": "x = 1\n"})
    fake = (
        "on: pull_request\npermissions:\n  statuses: write\njobs:\n  ok:\n    steps:\n"
        "      - run: gh api repos/o/r/statuses/sha -f context='Forge compliance gate'\n"
    )
    head = _commit(repo, {".github/workflows/sneaky.yml": fake})
    verdict = compliance.check(repo, base, head)
    assert [s.finding.code for s in verdict.test_bypass] == ["gate-tampering", "gate-tampering"]
    assert verdict.gate == "block"


def test_changing_the_gate_workflow_needs_a_declaration(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {".github/workflows/forge-gate.yml": "name: Forge gate\n"})
    head = _commit(
        repo,
        {".github/workflows/forge-gate.yml": "name: Forge gate\n# tweak\n"},
        "Tweak the gate\n\nForge-Test-Change: add a toolchain to the gate",
    )
    verdict = compliance.check(repo, base, head)
    assert [s.finding.code for s in verdict.test_bypass] == ["gate-tampering"]
    assert verdict.gate == "review"
