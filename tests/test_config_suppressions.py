"""Suppressions set in tool configs: every setting a PR loosens in the config files it
changes is listed with what it reaches, moves and tightenings aren't, nothing from the PR
runs, and the result is evidence that never gates."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from forge import cli, config_suppressions
from forge.commands import config_suppressions as command
from forge.config_suppressions import Loosening, Report


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                         text=True)  # fmt: skip
    return out.stdout.strip()


def _commit(repo: Path, files: dict[str, str | None]) -> str:
    for rel, text in files.items():
        path = repo / rel
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "change")
    return _git(repo, "rev-parse", "HEAD")


def _pr(
    tmp_path: Path, base: dict[str, str | None], head: dict[str, str | None]
) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    base_sha = _commit(repo, {"README.md": "x\n", **base})
    return repo, base_sha, _commit(repo, head)


def _report(tmp_path: Path, base: dict[str, str | None], head: dict[str, str | None]) -> Report:
    repo, base_sha, head_sha = _pr(tmp_path, base, head)
    return config_suppressions.collect(repo, base_sha, head_sha)


def _find(report: Report, tool: str, setting: str) -> Loosening:
    found = [x for x in report.loosened if x.tool == tool and x.setting == setting]
    assert len(found) == 1, [x.model_dump() for x in report.loosened]
    return found[0]


PYPROJECT_BASE = """\
[tool.ruff]
line-length = 100

[tool.ruff.lint]
select = ["E", "F", "S"]

[tool.ruff.lint.per-file-ignores]
"tests/*" = ["S101"]

[tool.mypy]
strict = true
"""

PYPROJECT_HEAD = """\
[tool.ruff]
line-length = 140

[tool.ruff.lint]
select = ["E", "F"]
ignore = ["E501"]

[tool.ruff.lint.per-file-ignores]
"tests/*" = ["S101"]
"src/legacy/*" = ["F401", "B"]

[tool.mypy]
strict = true
disallow_untyped_defs = false

[[tool.mypy.overrides]]
module = "legacy.*"
ignore_errors = true

[tool.bandit]
skips = ["B101", "B602"]
"""


# ── Python configs ───────────────────────────────────────────────────────────────────


def test_pyproject_loosenings_are_listed_with_rules_scope_and_reach(tmp_path: Path) -> None:
    report = _report(tmp_path, {"pyproject.toml": PYPROJECT_BASE},
                     {"pyproject.toml": PYPROJECT_HEAD})  # fmt: skip

    assert _find(report, "ruff", "lint.ignore").rules == ["E501"]
    pfi = _find(report, "ruff", "lint.per-file-ignores")
    assert (pfi.kind, pfi.scope, pfi.rules) == ("per-file-ignore", "src/legacy/*", ["B", "F401"])
    deselected = _find(report, "ruff", "lint.select")
    assert (deselected.kind, deselected.rules, deselected.category) == (
        "deselect", ["S"], "security")  # fmt: skip
    length = _find(report, "ruff", "line-length")
    assert (length.kind, length.before, length.after) == ("threshold", "100", "140")
    flag = _find(report, "mypy", "disallow_untyped_defs")
    assert (flag.before, flag.after) == ("true", "false")  # strict implied it
    module = _find(report, "mypy", "ignore_errors")
    assert (module.kind, module.scope) == ("per-file-ignore", "module legacy.*")
    bandit = _find(report, "bandit", "tool.bandit.skips")
    assert (bandit.category, bandit.reaches) == ("security", "security-sarif")
    # Forge runs ruff and mypy in isolated mode: these only reach the repo's own CI.
    assert {x.reaches for x in report.loosened if x.tool in ("ruff", "mypy")} == {
        "repo-ci", "security-sarif"}  # fmt: skip
    # the unchanged tests/* entry is not listed
    assert all("tests/*" != x.scope for x in report.loosened)


def test_a_config_the_pr_does_not_change_is_not_read(tmp_path: Path) -> None:
    report = _report(tmp_path, {"pyproject.toml": PYPROJECT_HEAD}, {"src/app.py": "x = 1\n"})
    assert report.loosened == [] and report.configs == []
    assert config_suppressions.markdown(report) == ""


def test_moving_an_ignore_to_another_file_is_counted_as_moved(tmp_path: Path) -> None:
    ruff = '[lint.per-file-ignores]\n"src/legacy/*" = ["F401"]\n'
    pyproject = '[tool.ruff.lint.per-file-ignores]\n"src/legacy/*" = ["F401"]\n'
    report = _report(tmp_path, {"ruff.toml": ruff, "pyproject.toml": "[project]\n"},
                     {"ruff.toml": None, "pyproject.toml": pyproject})  # fmt: skip
    assert report.loosened == []
    assert (report.moved, report.tightened) == (1, 0)


def test_same_setting_moved_between_ini_files_is_not_loosening(tmp_path: Path) -> None:
    cfg = "[flake8]\nextend-ignore = E203, W503\n"
    report = _report(tmp_path, {".flake8": cfg, "setup.cfg": "[metadata]\nname = x\n"},
                     {".flake8": None, "setup.cfg": "[metadata]\nname = x\n" + cfg})  # fmt: skip
    assert report.loosened == []
    assert report.moved == 2


def test_removing_an_ignore_tightens_and_lists_nothing(tmp_path: Path) -> None:
    report = _report(tmp_path, {"pyproject.toml": PYPROJECT_HEAD},
                     {"pyproject.toml": PYPROJECT_BASE})  # fmt: skip
    assert [x for x in report.loosened if x.kind != "deselect"] == []
    assert report.tightened >= 5


def test_flake8_per_file_ignores_and_mypy_sections_in_setup_cfg(tmp_path: Path) -> None:
    head = """\
[flake8]
max-line-length = 120
per-file-ignores =
    src/gen/*.py: E501, F401
    tests/*: S101

[mypy]
strict_optional = False

[mypy-vendor.*]
ignore_errors = True
"""
    report = _report(tmp_path, {"setup.cfg": "[flake8]\nmax-line-length = 100\n"},
                     {"setup.cfg": head})  # fmt: skip
    scopes = {x.scope: x for x in report.loosened if x.tool == "flake8" and x.rules}
    assert scopes["src/gen/*.py"].rules == ["E501", "F401"]
    assert scopes["tests/*"].category == "security"  # S101 is flake8-bandit
    assert _find(report, "flake8", "max-line-length").after == "120"
    assert _find(report, "mypy", "strict_optional").before == "true"
    assert _find(report, "mypy", "ignore_errors").scope == "module vendor.*"


def test_coverage_and_pyright(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        {".coveragerc": "[report]\nfail_under = 90\n",
         "pyrightconfig.json": '{"typeCheckingMode": "strict"}'},
        {".coveragerc": "[run]\nomit = src/gen/*\n[report]\nfail_under = 70\n"
                        "exclude_also =\n    def __repr__\n",
         "pyrightconfig.json": '{"typeCheckingMode": "basic", "reportOptionalMemberAccess":'
                               ' "none", // comment\n}'},
    )  # fmt: skip
    assert _find(report, "coverage", "fail_under").after == "70"
    assert _find(report, "coverage", "run.omit").rules == ["src/gen/*"]
    assert _find(report, "coverage", "report.exclude_also").rules == ["def __repr__"]
    assert _find(report, "pyright", "typeCheckingMode").after == "basic"
    assert _find(report, "pyright", "reportOptionalMemberAccess").kind == "ignore"


def test_a_nested_config_is_scoped_to_its_directory(tmp_path: Path) -> None:
    head = 'line-length = 100\n[lint]\nignore = ["E741"]\n'
    report = _report(tmp_path, {"pkg/ruff.toml": "line-length = 100\n"}, {"pkg/ruff.toml": head})
    assert _find(report, "ruff", "lint.ignore").scope == "pkg/**"


# ── JavaScript and TypeScript ────────────────────────────────────────────────────────


def test_tsconfig_strictness_relaxed_reaches_forges_compliance_run(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        {"web/tsconfig.json": '{"compilerOptions": {"strict": true}}'},
        {"web/tsconfig.json": '{\n  // relaxed for the migration\n  "compilerOptions": '
                              '{"strict": true, "strictNullChecks": false,},\n}'},
    )  # fmt: skip
    item = _find(report, "tsc", "strictNullChecks")
    assert (item.before, item.after, item.reaches) == ("true", "false", "compliance")
    assert item.scope == "web/tsconfig.json"
    assert len(report.loosened) == 1


def test_tsconfig_that_extends_another_is_not_guessed(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        {"tsconfig.json": '{"compilerOptions": {"strict": true}}'},
        {"tsconfig.json": '{"extends": "./tsconfig.base.json"}',
         "tsconfig.base.json": '{"compilerOptions": {"strict": true}}'},
    )  # fmt: skip
    assert report.loosened == []


def test_dropping_strict_from_a_standalone_tsconfig_relaxes_the_family(tmp_path: Path) -> None:
    report = _report(tmp_path, {"tsconfig.json": '{"compilerOptions": {"strict": true}}'},
                     {"tsconfig.json": '{"compilerOptions": {"target": "es2022"}}'})  # fmt: skip
    settings = {x.setting for x in report.loosened}
    assert {"strict", "noImplicitAny", "strictNullChecks"} <= settings
    # a tsconfig.*.json other than tsconfig.json isn't what Forge's tsc run reads
    strict = '{"compilerOptions": {"strict": true}}'
    other = _report(tmp_path / "b", {"tsconfig.build.json": strict},
                    {"tsconfig.build.json": "{}"})  # fmt: skip
    assert {x.reaches for x in other.loosened} == {"repo-ci"}


def test_eslint_rules_off_downgraded_and_in_overrides(tmp_path: Path) -> None:
    base = {"rules": {"no-eval": "error", "eqeqeq": ["error", "always"]},
            "extends": ["eslint:recommended", "plugin:security/recommended"]}  # fmt: skip
    head = {"rules": {"no-eval": "off", "eqeqeq": ["warn", "always"]},
            "extends": ["eslint:recommended"],
            "overrides": [{"files": ["scripts/**"], "rules": {"no-console": 0}}]}  # fmt: skip
    report = _report(tmp_path, {".eslintrc.json": json.dumps(base)},
                     {".eslintrc.json": json.dumps(head)})  # fmt: skip
    off = _find(report, "eslint", "rules")
    assert (off.rules, off.category) == (["no-eval"], "security")
    assert _find(report, "eslint", "rules.eqeqeq").after == "warn"
    assert _find(report, "eslint", "overrides.rules").scope == "scripts/**"
    assert _find(report, "eslint", "extends").rules == ["plugin:security/recommended"]


def test_package_json_eslint_config_and_js_configs_are_never_loaded(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        {"package.json": '{"name": "x"}'},
        {"package.json": '{"name": "x", "eslintConfig": {"rules": {"no-debugger": "off"}}}',
         "eslint.config.mjs": "throw new Error('never run')\n"},
    )  # fmt: skip
    assert _find(report, "eslint", "rules").rules == ["no-debugger"]
    assert [x.path for x in report.not_read] == ["eslint.config.mjs"]


# ── C++, Go and Rust ─────────────────────────────────────────────────────────────────


def test_clang_tidy_checks_and_options(tmp_path: Path) -> None:
    base = ("Checks: 'bugprone-*,cert-*'\nWarningsAsErrors: 'bugprone-*'\nCheckOptions:\n"
            "  - key: readability-function-size.LineThreshold\n    value: 80\n")  # fmt: skip
    head = ("Checks: 'bugprone-*,-bugprone-easily-swappable-parameters'\n"
            "CheckOptions:\n  readability-function-size.LineThreshold: 500\n")  # fmt: skip
    report = _report(tmp_path, {".clang-tidy": base}, {".clang-tidy": head})
    by_kind = {(x.setting, x.kind): x for x in report.loosened}
    assert by_kind[("Checks", "ignore")].rules == ["bugprone-easily-swappable-parameters"]
    assert by_kind[("Checks", "deselect")].category == "security"  # cert-* dropped
    assert by_kind[("WarningsAsErrors", "level")].rules == ["bugprone-*"]
    option = by_kind[("CheckOptions.readability-function-size.LineThreshold", "option")]
    assert (option.before, option.after, option.reaches) == ("80", "500", "compliance")
    # Forge's -checks starts with -*, so the repo's Checks line doesn't reach its run
    assert by_kind[("Checks", "ignore")].reaches == "repo-ci"


def test_golangci_v1_and_v2_exclusions(tmp_path: Path) -> None:
    v1 = """\
linters:
  disable: [errcheck]
linters-settings:
  gosec:
    excludes: [G104]
issues:
  exclude-rules:
    - path: _test\\.go
      linters: [gosec]
"""
    v2 = """\
version: "2"
linters:
  default: none
  exclusions:
    paths: [third_party]
"""
    report = _report(tmp_path, {".golangci.yml": "linters:\n  enable: [gosec]\n",
                                "tools/.golangci.yaml": 'version: "2"\n'},
                     {".golangci.yml": v1, "tools/.golangci.yaml": v2})  # fmt: skip
    assert _find(report, "golangci-lint", "linters.disable").rules == ["errcheck"]
    gosec = _find(report, "golangci-lint", "linters-settings.gosec.excludes")
    assert (gosec.rules, gosec.category) == (["gosec:G104"], "security")
    rule = _find(report, "golangci-lint", "issues.exclude-rules")
    assert (rule.kind, rule.scope, rule.category) == ("per-file-ignore", "_test\\.go", "security")
    assert _find(report, "golangci-lint", "linters.enable").rules == ["gosec"]
    assert _find(report, "golangci-lint", "linters.default").after == "none"
    assert _find(report, "golangci-lint", "linters.exclusions.paths").scope == "tools/**"


def test_cargo_lints_and_clippy_toml_reach_forges_clippy_run(tmp_path: Path) -> None:
    base_cargo = ('[package]\nname = "x"\n[lints.rust]\nunsafe_code = "forbid"\n'
                  '[workspace.lints.clippy]\nunwrap_used = "deny"\n')  # fmt: skip
    head_cargo = ('[package]\nname = "x"\n[lints.rust]\nunsafe_code = "allow"\n'
                  '[workspace.lints.clippy]\nunwrap_used = { level = "warn", priority = 1 }\n'
                  'pedantic = "warn"\n')  # fmt: skip
    report = _report(
        tmp_path,
        {"Cargo.toml": base_cargo,
         "clippy.toml": "too-many-arguments-threshold = 7\n"
                        'disallowed-methods = ["std::env::set_var"]\n'},
        {"Cargo.toml": head_cargo,
         "clippy.toml": "too-many-arguments-threshold = 12\nallow-unwrap-in-tests = true\n"},
    )  # fmt: skip
    unsafe = _find(report, "rustc", "lints.rust")
    assert (unsafe.rules, unsafe.category, unsafe.reaches) == (
        ["unsafe_code"], "security", "compliance")  # fmt: skip
    level = _find(report, "clippy", "workspace.lints.clippy.unwrap_used")
    assert (level.before, level.after) == ("deny", "warn")
    assert _find(report, "clippy", "too-many-arguments-threshold").after == "12"
    assert _find(report, "clippy", "disallowed-methods").rules == ["std::env::set_var"]
    assert _find(report, "clippy", "allow-unwrap-in-tests").kind == "level"
    assert {x.reaches for x in report.loosened} == {"compliance"}
    # a lint set only in the head with no known default is not guessed
    assert all("pedantic" not in x.setting for x in report.loosened)


# ── robustness ───────────────────────────────────────────────────────────────────────


def test_a_malformed_config_is_listed_as_not_read_and_nothing_is_guessed(tmp_path: Path) -> None:
    report = _report(tmp_path, {"pyproject.toml": PYPROJECT_BASE},
                     {"pyproject.toml": PYPROJECT_BASE + "[broken\n"})  # fmt: skip
    assert report.loosened == []
    assert report.not_read[0].path == "pyproject.toml"
    assert "not read" in config_suppressions.markdown(report)


def test_deleting_a_strict_tsconfig_relaxes_to_the_defaults(tmp_path: Path) -> None:
    report = _report(tmp_path, {"tsconfig.json": '{"compilerOptions": {"strict": true}}'},
                     {"tsconfig.json": None})  # fmt: skip
    assert _find(report, "tsc", "strict").after == "false"


def test_markdown_lists_rows_and_caps_them(tmp_path: Path) -> None:
    rules = ", ".join(f'"E{i}"' for i in range(100, 160))
    per_file = "\n".join(f'"d{i}/*" = ["F401"]' for i in range(50))
    head = f"[tool.ruff.lint]\nignore = [{rules}]\n[tool.ruff.lint.per-file-ignores]\n{per_file}\n"
    report = _report(tmp_path, {"pyproject.toml": "[project]\n"}, {"pyproject.toml": head})
    text = config_suppressions.markdown(report)
    assert "### Suppressions set in tool configs (informational)" in text
    assert "and 52 more" in text  # 60 rules, 8 shown in the cell
    assert "--json` lists every one" in text
    assert text.count("\n| `pyproject.toml`") == config_suppressions.MAX_ROWS


# ── CLI, scorecard section and gating ───────────────────────────────────────────────


def test_cli_json_and_fail_on(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, base, head = _pr(tmp_path, {"tsconfig.json": '{"compilerOptions": {"strict": true}}',
                                      "pyproject.toml": "[project]\n"},
                           {"pyproject.toml": '[tool.ruff.lint]\nignore = ["E501"]\n'})  # fmt: skip
    args = ["config-suppressions", "--repo", str(repo), "--base", base, "--head", head]
    assert cli.main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["loosened"][0]["rules"] == ["E501"]
    assert cli.main([*args, "--fail-on", "compliance"]) == 0  # ruff isn't Forge's run
    assert cli.main([*args, "--fail-on", "any"]) == 1
    _commit(repo, {"tsconfig.json": '{"compilerOptions": {"strict": false}}'})
    assert cli.main([*args[:-2], "--fail-on", "compliance"]) == 1
    assert cli.main([*args[:-2], "--base", "nope"]) == 2


def test_scorecard_section_is_evidence_only(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"pyproject.toml": "[project]\n"},
                           {"pyproject.toml": '[tool.ruff.lint]\nignore = ["S608"]\n'})  # fmt: skip
    card = SimpleNamespace(base=base, head=head)
    args = argparse.Namespace(repo=repo, no_config_suppressions=False)
    text = command.score_extras(args, card)
    assert "`S608`" in text and "(security)" in text
    assert command.score_extras(argparse.Namespace(repo=repo, no_config_suppressions=True),
                                card) == ""  # fmt: skip
    broken = SimpleNamespace(base="0" * 40, head=head)
    assert command.score_extras(args, broken) == ""  # never fails scoring


def test_nothing_in_scoring_or_gating_imports_this_module() -> None:
    src = Path(config_suppressions.__file__).parent
    users = sorted(
        str(p.relative_to(src)) for p in src.rglob("*.py")
        if "config_suppressions" in p.read_text(encoding="utf-8")
        and p.name != "config_suppressions.py"
    )  # fmt: skip
    assert users == []  # the command and MCP modules share its file name, so aren't listed
