"""Compliance for JavaScript: tsc --checkJs, ESLint and Prettier, rules and test integrity.

Tests that need Node are skipped when npm isn't installed or the pinned tools can't be
installed; the static parts (routing, rule checks, test integrity, the ESLint config) always
run.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from forge import compliance, rulecheck, testrun
from forge import standards as std_mod
from forge.compliance import LanguageResult, Verdict
from forge.runners import RunResult, get_runner
from forge.runners import typescript as js_runner
from tests.test_compliance import _commit as _commit_msg
from tests.test_compliance import _repo

needs_npm = pytest.mark.skipif(shutil.which("npm") is None, reason="npm is not installed")


def _commit(repo: Path, files: dict[str, str | None], message: str = "change") -> str:
    return _commit_msg(repo, files, message)


def _lang(verdict: Verdict, language: str) -> LanguageResult:
    return next(r for r in verdict.languages if r.language == language)


def _codes(result: LanguageResult) -> list[str]:
    return sorted(s.finding.code for s in result.new)


def _tool_errors(result: LanguageResult) -> list[str]:
    """Checks that couldn't run, apart from the tests (which need test evidence)."""
    return [e for e in result.check_errors if not e.startswith("tests")]


def _js() -> std_mod.Standards:
    return std_mod.load("javascript").standards


# ── routing ─────────────────────────────────────────────────────────────────────────


def test_javascript_is_a_language_with_a_runner() -> None:
    assert "javascript" in std_mod.available_languages()
    runner = get_runner("javascript")
    assert runner is not None and runner.language == "javascript"


@pytest.mark.parametrize("suffix", [".js", ".jsx", ".mjs", ".cjs"])
def test_every_javascript_suffix_is_javascript_not_typescript(suffix: str) -> None:
    loaded = {lang: std_mod.load(lang).standards for lang in std_mod.available_languages()}
    owners = [lang for lang, std in loaded.items() if std.covers(f"src/a{suffix}")]
    assert owners == ["javascript"]


def test_typescript_files_stay_typescript() -> None:
    assert not _js().covers("src/a.ts")
    assert not _js().covers("src/a.tsx")


def test_a_javascript_change_is_no_longer_unscored(tmp_path: Path) -> None:
    """Before JavaScript had standards, a .js change was 'unscored code'."""
    repo = _repo(tmp_path)
    base = _commit(repo, {"README.md": "x\n"})
    head = _commit(repo, {"src/a.js": "export const a = 1;\n"})
    verdict = compliance.check(repo, base, head)
    assert [(r.language, r.status) for r in verdict.languages] == [("javascript", "scored")]
    assert not any("not scored" in reason for reason in verdict.incomplete_evidence)


def test_rules_enforced_by_eslint_and_tsc_are_not_listed_for_review() -> None:
    assert rulecheck.not_enforced("javascript", _js()) == []


def test_jest_or_vitest_is_detected_from_package_json(tmp_path: Path) -> None:
    (tmp_path / "package.json").write_text('{"devDependencies": {"vitest": "3"}}\n')
    assert testrun.detect_tool(tmp_path, "javascript", _js()) == "vitest"
    (tmp_path / "package.json").write_text('{"devDependencies": {"jest": "30"}}\n')
    assert testrun.detect_tool(tmp_path, "javascript", _js()) == "jest"


# ── rules and test integrity, no Node needed ──────────────────────────────────────


def test_eval_is_a_blocking_rule_without_node(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/a.js": "export const a = 1;\n"})
    head = _commit(repo, {"src/a.js": "export const a = eval('1');\n"})
    verdict = compliance.check(repo, base, head)
    js = _lang(verdict, "javascript")
    assert "js.no-eval" in {s.finding.rule_id for s in js.new}
    assert "js.no-eval" in js.blocking_rules
    assert verdict.gate == "block"


def test_javascript_trivial_and_assertion_free_tests(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.test.js": "it('adds', () => {\n  expect(1 + 1).toBe(2);\n});\n"})
    head = _commit(
        repo,
        {
            "a.test.js": (
                "it('adds', () => {\n  expect(true).toBe(true);\n});\n\n"
                "it('new', () => {\n  const x = 1;\n});\n"
            )
        },
    )
    codes = _codes(_lang(compliance.check(repo, base, head), "javascript"))
    assert "test-without-assertions" in codes
    assert "assertion-trivial" in codes


# ── the runner, with tools faked ──────────────────────────────────────────────────


def test_eslint_config_names_the_standards_rules_and_test_globals() -> None:
    config = js_runner.js_eslint_config(_js())
    for code in ("no-eval", "no-implied-eval", "no-new-func", "eqeqeq", "no-var"):
        assert f'"{code}": "error"' in config
    assert "globals.jest" in config and '"**/*.test.js"' in config
    assert "typescript-eslint" not in config  # no type-aware rules for JavaScript


def test_minified_and_bundled_files_are_never_checked(tmp_path: Path) -> None:
    result = js_runner.JavaScriptRunner().run(
        tmp_path, ["dist/app.min.js", "dist/main.bundle.js", "dist/1.chunk.js"], _js(), tmp_path
    )
    assert result == RunResult(checks_not_supported=["tests"])


def test_nearest_tsconfig_or_jsconfig_is_the_project(tmp_path: Path) -> None:
    (tmp_path / "web" / "src").mkdir(parents=True)
    (tmp_path / "web" / "jsconfig.json").write_text("{}\n")
    (tmp_path / "tsconfig.json").write_text("{}\n")
    found = js_runner.js_project_config(tmp_path, "web/src/a.js")
    assert found == tmp_path / "web" / "jsconfig.json"
    assert js_runner.js_project_config(tmp_path, "b.js") == tmp_path / "tsconfig.json"
    (tmp_path / "tsconfig.json").unlink()
    assert js_runner.js_project_config(tmp_path, "lib/b.js") is None


def _fake_tsc(monkeypatch: pytest.MonkeyPatch, stdout: str, code: int) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake(
        args: list[str], cwd: Path, work: Path, **_: object
    ) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, code, stdout, "")

    monkeypatch.setattr(js_runner, "run", fake)
    return calls


def test_checkjs_without_a_config_checks_the_files_themselves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_tsc(monkeypatch, "", 0)
    result = RunResult()
    js_runner.JavaScriptRunner().typecheck(
        tmp_path / "bin", None, tmp_path, tmp_path, ["src/a.js"], result, tmp_path
    )
    (args,) = calls
    assert {"--allowJs", "--checkJs", "--noEmit"} <= set(args)
    assert args[-1] == "src/a.js" and "-p" not in args
    assert result.checks_run == ["typecheck"]


def test_checkjs_with_a_config_uses_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake_tsc(monkeypatch, "", 0)
    js_runner.JavaScriptRunner().typecheck(
        tmp_path / "bin", tmp_path / "jsconfig.json", tmp_path, tmp_path, ["a.js"], RunResult(),
        tmp_path,
    )  # fmt: skip
    (args,) = calls
    assert args[-2:] == ["-p", "jsconfig.json"] and "--checkJs" in args


def test_type_errors_in_typescript_files_are_left_to_the_typescript_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = (
        "src/a.js(2,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"
        "src/b.ts(1,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"
    )
    _fake_tsc(monkeypatch, out, 2)
    result = RunResult()
    js_runner.JavaScriptRunner().typecheck(
        tmp_path / "bin", tmp_path / "tsconfig.json", tmp_path, tmp_path, ["src/a.js"], result,
        tmp_path,
    )  # fmt: skip
    assert [(f.path, f.code) for f in result.findings] == [("src/a.js", "TS2322")]


def test_checkjs_that_did_not_type_check_could_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_tsc(monkeypatch, "error TS5023: Unknown compiler option 'x'.\n", 1)
    result = RunResult()
    js_runner.JavaScriptRunner().typecheck(
        tmp_path / "bin", None, tmp_path, tmp_path, ["a.js"], result, tmp_path
    )
    assert "typecheck" in result.checks_failed_to_run
    assert result.checks_run == []


def test_type_errors_are_hygiene_and_eslint_proofs_are_defects() -> None:
    tiers = _js().tiers
    assert tiers.classify("TS2339", "hygiene") == "hygiene"
    assert tiers.classify("no-undef", "hygiene") == "defect"
    assert tiers.classify("parse", "hygiene") == "defect"
    assert tiers.classify("no-unused-vars", "cosmetic") == "hygiene"
    assert tiers.classify("dependency-missing", "hygiene") == "evidence"


def test_mts_diagnostics_are_dropped_and_mjs_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = (
        "a.mts(1,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"
        "a.mjs(1,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"
    )
    _fake_tsc(monkeypatch, out, 2)
    result = RunResult()
    js_runner.JavaScriptRunner().typecheck(
        tmp_path / "bin", None, tmp_path, tmp_path, ["a.mjs"], result, tmp_path
    )
    assert [f.path for f in result.findings] == ["a.mjs"]


def test_typescript_keeps_its_own_toolchain_and_config() -> None:
    """JavaScript's pins live in a separate toolchain directory; TypeScript's are unchanged."""
    ts, js = js_runner.TypeScriptRunner(), js_runner.JavaScriptRunner()
    assert "globals" not in {name for name, _, _ in js_runner._TS_PACKAGES}  # noqa: SLF001
    assert js.reported == ("typescript", "eslint", "globals", "prettier")
    assert ts.reported == ("typescript", "eslint", "prettier")
    ts_config = ts.eslint_config(std_mod.load("typescript").standards)
    assert "recommendedTypeChecked" in ts_config and "globals" not in ts_config


# ── end to end, with the pinned Node tools ────────────────────────────────────────


@needs_npm
def test_javascript_tsc_eslint_and_prettier_end_to_end(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/a.js": "export const a = 1;\n"})
    head = _commit(
        repo,
        {
            "src/b.js": (
                "/** @param {number} n */\nexport function b(n) {\n  return n.toUpperCase();\n}\n"
            ),
            "src/c.cjs": "var x = 1\nif (x == 2) {\n  undefinedName();\n}\nmodule.exports = x;\n",
        },
    )
    verdict = compliance.check(repo, base, head)
    js = _lang(verdict, "javascript")
    if _tool_errors(js):
        pytest.skip(f"the Node toolchain could not run here: {_tool_errors(js)}")
    assert {"typecheck", "lint", "format"} <= set(js.checks_run)
    codes = _codes(js)
    assert "TS2339" in codes  # toUpperCase on a number, from the JSDoc type
    assert "no-undef" in codes
    assert "format" in codes  # c.cjs has no semicolon after `var x = 1`
    rules = {s.finding.rule_id for s in js.new}
    assert {"js.eqeqeq", "js.no-var"} <= rules
    assert "globals" in js.tool_versions
    assert js.toolchain_mismatch == []


@needs_npm
def test_node_globals_and_test_globals_are_not_undefined(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"README.md": "x\n"})
    source = "const fs = require('fs');\n\nmodule.exports = fs.existsSync(process.cwd());\n"
    test = "describe('a', () => {\n  it('runs', () => {\n    expect(1).toBe(1);\n  });\n});\n"
    head = _commit(repo, {"lib/a.js": source, "lib/a.test.js": test})
    js = _lang(compliance.check(repo, base, head), "javascript")
    if _tool_errors(js):
        pytest.skip(f"the Node toolchain could not run here: {_tool_errors(js)}")
    assert "no-undef" not in _codes(js)
