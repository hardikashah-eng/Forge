"""propose-standards: Forge adopts what a repo's own linter config deliberately allows."""

import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from forge import adopt, cli, compliance, lintconfig, lintignore, standards
from forge.findings import Finding, Kind
from forge.runners import RunResult
from forge.runners.python import PythonRunner, _ruff_config_args
from forge.standards import Standards


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str = "commit") -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "t@e.com"],
        ["config", "user.name", "t"],
    ):
        _git(repo, *args)
    _commit(repo, files, "init")
    return repo


def _entries(proposal: adopt.Proposal, language: str) -> dict[tuple[str, str], str]:
    """(setting, value) -> status, for one language."""
    return {(e.setting, str(e.value)): e.status for e in proposal.languages[language].entries}


def _lint(proposal: adopt.Proposal, language: str) -> dict[str, Any]:
    checks: dict[str, Any] = proposal.languages[language].override.get("checks", {})
    lint: dict[str, Any] = checks.get("lint", {})
    return lint


def _live(proposal: adopt.Proposal, language: str) -> Standards:
    """The standards Forge would use once a person saved the proposal as the live file."""
    doc = proposal.languages[language].document(proposal.revision)
    return standards.with_override(language, yaml.safe_load(yaml.safe_dump(doc)))


def _finding(tool: str, code: str, path: str, kind: Kind = "lint") -> Finding:
    return Finding(kind=kind, tool=tool, code=code, path=path, line=1, message="m", snippet="x")


def _flagged(finding: Finding, std: Standards) -> bool:
    return bool(lintignore.apply([finding], std))


# --- ruff ---------------------------------------------------------------------------

PYPROJECT = """\
[project]
name = "demo"
requires-python = ">=3.8"

[tool.ruff]
line-length = 120

[tool.ruff.lint]
select = ["E4", "E7", "E9", "F", "B", "I"]
ignore = ["E501", "B008", "F401", "E722", "D100", "N802"]

[tool.ruff.lint.per-file-ignores]
"tests/*" = ["S101", "B011"]

[tool.ruff.lint.mccabe]
max-complexity = 12
"""


def test_ruff_settings_are_adopted_with_their_source(tmp_path: Path) -> None:
    proposal = adopt.propose(_repo(tmp_path, {"pyproject.toml": PYPROJECT}))
    got = _entries(proposal, "python")
    assert got[("tool.ruff.line-length", "120")] == "adopted"
    assert got[("project.requires-python", ">=3.8")] == "adopted"
    assert got[("tool.ruff.lint.ignore", "E501")] == "adopted"  # cosmetic
    assert got[("tool.ruff.lint.ignore", "F401")] == "adopted"  # hygiene
    assert got[("tool.ruff.lint.ignore", "B008")] == "review"  # defect: left out
    assert got[("tool.ruff.lint.ignore", "E722")] == "kept"  # Forge's py.no-bare-except
    assert got[("tool.ruff.lint.ignore", "D100")] == "not-needed"
    assert got[("tool.ruff.lint.ignore", "N802")] == "recorded"  # Readability's locked rules
    assert got[("tool.ruff.lint.mccabe.max-complexity", "12")] == "recorded"
    assert got[("tool.ruff.lint.per-file-ignores.tests/*", "S101")] == "adopted"
    assert got[("tool.ruff.lint.per-file-ignores.tests/*", "B011")] == "review"
    # an explicit select leaves out families Forge runs: cosmetic ones are adopted
    assert got[("tool.ruff.lint.select", "UP")] == "adopted"
    assert got[("tool.ruff.lint.select", "E5")] == "adopted"
    assert got[("tool.ruff.lint.select", "S")] == "review"
    lint = _lint(proposal, "python")
    assert lint["line_length"] == 120 and lint["target_version"] == "py38"
    assert {"E501", "F401", "UP"} <= set(lint["ignore"]) and "B008" not in lint["ignore"]
    # the default per-file ignores survive: a check override replaces the whole table
    assert lint["per_file_ignores"]["tests/**"] == ["S101"]
    assert lint["per_file_ignores"]["tests/*"] == ["S101"]
    fmt = proposal.languages["python"].override["checks"]["format"]
    assert fmt == {"line_length": 120, "target_version": "py38"}
    assert all(e.source == "pyproject.toml" for e in proposal.languages["python"].entries)


def test_adopted_ruff_config_drops_the_findings_the_repo_allows(tmp_path: Path) -> None:
    proposal = adopt.propose(_repo(tmp_path, {"pyproject.toml": PYPROJECT}))
    default, adopted = standards.load("python").standards, _live(proposal, "python")
    for code in ("E501", "F401", "UP006", "E302"):
        f = _finding("ruff", code, "src/app.py")
        assert _flagged(f, default) and not _flagged(f, adopted), code
    for code in ("B008", "E722", "S608"):  # defect tier and Forge's own rule stay
        f = _finding("ruff", code, "src/app.py")
        assert _flagged(f, default) and _flagged(f, adopted), code


def test_ruff_toml_wins_over_pyproject_like_ruff_itself(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "ruff.toml": "line-length = 99\n[lint]\nignore = ['E226']\n",
            "pyproject.toml": "[tool.ruff]\nline-length = 70\n",
        },
    )
    proposal = adopt.propose(repo)
    files = {f.path: f.status for f in proposal.configs.files}
    assert files == {"ruff.toml": "read", "pyproject.toml": "not-read"}
    assert _lint(proposal, "python")["line_length"] == 99
    assert _entries(proposal, "python")[("lint.ignore", "E226")] == "adopted"


def test_pycodestyle_max_line_length_sets_the_lint_limit_only(tmp_path: Path) -> None:
    text = "line-length = 88\n[lint.pycodestyle]\nmax-line-length = 110\n"
    proposal = adopt.propose(_repo(tmp_path, {".ruff.toml": text}))
    checks = proposal.languages["python"].override["checks"]
    assert checks["lint"]["line_length"] == 110
    assert checks["format"]["line_length"] == 88


@pytest.mark.skipif(importlib.util.find_spec("ruff") is None, reason="ruff isn't importable")
def test_pinned_ruff_runs_with_the_adopted_line_length_and_target(tmp_path: Path) -> None:
    proposal = adopt.propose(_repo(tmp_path, {"pyproject.toml": PYPROJECT}))
    tree = tmp_path / "tree"
    tree.mkdir()
    long = "a" * 95
    (tree / "mod.py").write_text(
        f"from typing import List\n\n\ndef f(x: List[int]) -> List[int]:\n    return x  # {long}\n"
    )
    default, adopted = standards.load("python").standards, _live(proposal, "python")
    # same tool, same tree: only the adopted line length and target version differ
    for std in (default, adopted):
        std.checks = {
            "lint": std.checks["lint"].model_copy(update={"ignore": [], "select": ["E5", "UP"]})
        }
    before = PythonRunner().run(tree, ["mod.py"], default, tmp_path / "w1")
    after = PythonRunner().run(tree, ["mod.py"], adopted, tmp_path / "w2")
    assert {"E501", "UP006"} <= {f.code for f in before.findings}
    assert not after.findings


# --- ESLint -------------------------------------------------------------------------

ESLINTRC = """{
  // ESLint allows comments in its JSON config
  "extends": ["eslint:recommended"],
  "rules": {
    "@typescript-eslint/no-unsafe-assignment": "off",
    "@typescript-eslint/no-explicit-any": 0,
    "@typescript-eslint/no-misused-promises": ["off"],
    "no-console": "off",
    "camelcase": "off",
    "max-len": ["error", {"code": 120}],
    "complexity": ["warn", 10],
  },
  "overrides": [
    {"files": ["*.test.ts"], "rules": {"@typescript-eslint/no-unsafe-call": "off"}}
  ]
}
"""


def test_eslint_legacy_config_is_adopted(tmp_path: Path) -> None:
    proposal = adopt.propose(_repo(tmp_path, {".eslintrc.json": ESLINTRC}))
    got = _entries(proposal, "typescript")
    assert got[("rules.@typescript-eslint/no-unsafe-assignment", "off")] == "adopted"
    assert got[("rules.@typescript-eslint/no-explicit-any", "0")] == "kept"  # ts.no-explicit-any
    assert got[("rules.@typescript-eslint/no-misused-promises", "['off']")] == "review"
    assert got[("rules.no-console", "off")] == "not-needed"
    assert got[("rules.camelcase", "off")] == "recorded"
    assert got[("rules.max-len", "['error', {'code': 120}]")] == "recorded"
    assert got[("rules.complexity", "['warn', 10]")] == "recorded"
    assert got[("extends", "['eslint:recommended']")] == "recorded"
    lint = _lint(proposal, "typescript")
    assert lint["ignore"] == ["@typescript-eslint/no-unsafe-assignment"]
    assert lint["per_file_ignores"] == {"**/*.test.ts": ["@typescript-eslint/no-unsafe-call"]}
    default, adopted = standards.load("typescript").standards, _live(proposal, "typescript")
    for code, path, allowed in (
        ("@typescript-eslint/no-unsafe-assignment", "src/a.ts", True),
        ("@typescript-eslint/no-unsafe-call", "src/deep/a.test.ts", True),
        ("@typescript-eslint/no-unsafe-call", "src/a.ts", False),
        ("@typescript-eslint/no-explicit-any", "src/a.ts", False),
    ):
        f = _finding("eslint", code, path)
        assert _flagged(f, default)
        assert _flagged(f, adopted) is not allowed, (code, path)


def test_javascript_eslint_configs_are_present_but_never_read(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "eslint.config.mjs": "export default [];\n",
            ".eslintrc.js": "module.exports = {};\n",
            ".eslintrc.yaml": "rules:\n  no-console: 'off'\n",
        },
    )
    proposal = adopt.propose(repo)
    files = {f.path: (f.status, f.note) for f in proposal.configs.files}
    assert files["eslint.config.mjs"][0] == "not-read"
    assert files[".eslintrc.js"][0] == "not-read"
    assert "takes precedence" in files[".eslintrc.yaml"][1]
    assert not proposal.languages


def test_eslint_config_in_package_json_and_yaml(tmp_path: Path) -> None:
    package = {"name": "x", "eslintConfig": {"rules": {"@typescript-eslint/require-await": 0}}}
    proposal = adopt.propose(_repo(tmp_path, {"package.json": json.dumps(package)}))
    assert _lint(proposal, "typescript")["ignore"] == ["@typescript-eslint/require-await"]
    yml = ".eslintrc.yml", "rules:\n  '@typescript-eslint/require-await': 'off'\n"
    proposal = adopt.propose(_repo(tmp_path / "y", dict([yml])))
    assert _lint(proposal, "typescript")["ignore"] == ["@typescript-eslint/require-await"]


# --- golangci-lint ------------------------------------------------------------------

GOLANGCI_V1 = """\
linters:
  enable: [govet, errcheck]
  disable: [unused]
linters-settings:
  govet:
    disable: [composites, printf, copylocks]
  lll:
    line-length: 140
  gocyclo:
    min-complexity: 20
issues:
  exclude-rules:
    - path: _test\\.go
      linters: [errcheck]
"""

GOLANGCI_V2 = """\
version = "2"
[linters]
default = "none"
enable = ["errcheck"]
[linters.settings.govet]
disable = ["structtag"]
"""


def test_golangci_v1_govet_settings_are_adopted(tmp_path: Path) -> None:
    proposal = adopt.propose(_repo(tmp_path, {".golangci.yml": GOLANGCI_V1}))
    got = _entries(proposal, "go")
    assert got[("linters-settings.govet.disable", "composites")] == "adopted"  # hygiene
    assert got[("linters-settings.govet.disable", "printf")] == "review"  # defect
    assert got[("linters-settings.govet.disable", "copylocks")] == "kept"  # go.no-copied-locks
    assert got[("linters.disable", "unused")] == "not-needed"
    assert got[("linters-settings.lll.line-length", "140")] == "recorded"
    assert got[("linters-settings.gocyclo.min-complexity", "20")] == "recorded"
    assert got[("issues.exclude-rules", "1 rule(s)")] == "recorded"
    assert _lint(proposal, "go")["ignore"] == ["composites"]
    default, adopted = standards.load("go").standards, _live(proposal, "go")
    composites = _finding("go-vet", "composites", "pkg/a.go")
    assert _flagged(composites, default) and not _flagged(composites, adopted)
    printf = _finding("go-vet", "printf", "pkg/a.go")
    assert _flagged(printf, adopted)


def test_golangci_v2_without_govet_is_flagged_for_review(tmp_path: Path) -> None:
    proposal = adopt.propose(_repo(tmp_path, {".golangci.toml": GOLANGCI_V2}))
    got = _entries(proposal, "go")
    assert got[("linters.default", "govet")] == "review"
    assert got[("linters.settings.govet.disable", "structtag")] == "adopted"
    assert _lint(proposal, "go")["ignore"] == ["structtag"]


# --- clippy -------------------------------------------------------------------------

CARGO = """\
[package]
name = "demo"

[lints.clippy]
unwrap_used = "allow"
too_many_arguments = { level = "allow", priority = 1 }
pedantic = { level = "warn", priority = -1 }

[workspace.lints.rust]
dead_code = "allow"
"""


def test_clippy_settings_are_native_except_where_forge_rules_win(tmp_path: Path) -> None:
    files = {
        "clippy.toml": "cognitive-complexity-threshold = 30\nmsrv = '1.70'\n",
        "Cargo.toml": CARGO,
    }
    proposal = adopt.propose(_repo(tmp_path, files))
    got = _entries(proposal, "rust")
    assert got[("lints.clippy.unwrap_used", "allow")] == "kept"  # rs.no-unwrap-in-library
    assert got[("lints.clippy.too_many_arguments", str({"level": "allow", "priority": 1}))] == (
        "native"
    )
    assert got[("workspace.lints.rust.dead_code", "allow")] == "native"
    assert got[("cognitive-complexity-threshold", "30")] == "native"
    assert got[("msrv", "1.70")] == "native"
    assert ("lints.clippy.pedantic", str({"level": "warn", "priority": -1})) not in got
    assert not proposal.languages["rust"].changed  # clippy reads these files itself
    # Forge's rule keeps unwrap_used even though Cargo allows it
    unwrap = _finding("clippy", "clippy::unwrap_used", "src/lib.rs")
    assert _flagged(unwrap, _live(proposal, "rust"))


# --- clang-tidy ---------------------------------------------------------------------

CLANG_TIDY = """\
Checks: >
  -*,bugprone-*,-bugprone-easily-swappable-parameters,
  -performance-unnecessary-value-param,modernize-*,-modernize-use-trailing-return-type
CheckOptions:
  - key: readability-function-cognitive-complexity.Threshold
    value: 25
  - key: readability-identifier-naming.ClassCase
    value: CamelCase
  - key: modernize-loop-convert.MinConfidence
    value: reasonable
"""


def test_clang_tidy_checks_and_options(tmp_path: Path) -> None:
    proposal = adopt.propose(_repo(tmp_path, {".clang-tidy": CLANG_TIDY}))
    got = _entries(proposal, "cpp")
    assert got[("Checks", "bugprone-easily-swappable-parameters")] == "review"
    assert got[("Checks", "performance-unnecessary-value-param")] == "adopted"
    assert got[("Checks", "modernize-use-trailing-return-type")] == "not-needed"
    # "-*" with no performance-* or clang-analyzer-*: what Forge runs beyond them
    assert got[("Checks", "performance-*")] == "adopted"
    assert got[("Checks", "clang-analyzer-core.*")] == "review"
    for key in (
        "readability-function-cognitive-complexity.Threshold",
        "readability-identifier-naming.ClassCase",
        "modernize-loop-convert.MinConfidence",
    ):
        assert any(s == f"CheckOptions.{key}" and v == "native" for (s, _), v in got.items())
    default, adopted = standards.load("cpp").standards, _live(proposal, "cpp")
    perf = _finding("clang-tidy", "performance-unnecessary-value-param", "src/a.cc")
    assert _flagged(perf, default) and not _flagged(perf, adopted)
    swappable = _finding("clang-tidy", "bugprone-easily-swappable-parameters", "src/a.cc")
    assert _flagged(swappable, adopted)


# --- combined, malformed, end to end ------------------------------------------------


def test_combined_repo_writes_one_proposal_per_language(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "pyproject.toml": PYPROJECT,
            ".eslintrc.json": ESLINTRC,
            ".golangci.yml": GOLANGCI_V1,
            "Cargo.toml": CARGO,
            ".clang-tidy": CLANG_TIDY,
            "sub/ruff.toml": "line-length = 80\n",
            "node_modules/x/.eslintrc.json": "{}",
        },
    )
    assert cli.main(["propose-standards", "--repo", str(repo)]) == 0
    out = repo / ".forge" / "standards"
    assert sorted(p.name for p in out.iterdir()) == [
        f"{lang}.proposed.yaml" for lang in ("cpp", "go", "python", "rust", "typescript")
    ]
    assert not (out / "python.yaml").exists()  # the live file is a person's to save
    doc = yaml.safe_load((out / "python.proposed.yaml").read_text())
    assert doc["checks"]["lint"]["line_length"] == 120
    assert all({"setting", "source", "status"} <= set(e) for e in doc["adopted_from_linters"])
    files = {f.path: f.status for f in adopt.propose(repo).configs.files}
    assert files["sub/ruff.toml"] == "not-read"
    assert "node_modules/x/.eslintrc.json" not in files
    # deterministic: the same tree gives the same proposal
    again = adopt.summary(adopt.propose(repo))
    assert again == adopt.summary(adopt.propose(repo))


def test_malformed_configs_are_reported_not_raised(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "pyproject.toml": "[tool.ruff\nline-length = 1\n",
            ".eslintrc.json": '{"rules": {',
            ".golangci.yml": "linters: [unclosed\n",
            "clippy.toml": "= 3\n",
            ".clang-tidy": "Checks: {a: 1}\n",
            "Cargo.toml": "[lints.clippy]\nunwrap_used = 'allow'\n[[",
        },
    )
    proposal = adopt.propose(repo)
    statuses = {f.path: f.status for f in proposal.configs.files}
    assert statuses == {
        p: "malformed"
        for p in (
            "pyproject.toml",
            ".eslintrc.json",
            ".golangci.yml",
            "clippy.toml",
            ".clang-tidy",
            "Cargo.toml",
        )
    }
    assert not proposal.configs.settings and not proposal.languages


def test_shape_errors_are_malformed_too() -> None:
    configs = lintconfig.parse(
        {
            "ruff.toml": "line-length = 'long'\n",
            ".golangci.yaml": "linters:\n  disable: {a: 1}\n",
            ".eslintrc.json": '{"overrides": {"files": 1}}',
        }
    )
    assert {f.path: f.status for f in configs.files} == {
        "ruff.toml": "malformed",
        ".golangci.yaml": "malformed",
        ".eslintrc.json": "malformed",
    }
    assert not configs.settings


def test_existing_reviewed_override_is_kept(tmp_path: Path) -> None:
    reviewed = {
        "language": "python",
        "checks": {"lint": {"per_file_ignores": {"scripts/**": ["T201"]}}},
        "rules": [
            {
                "id": "py.extra",
                "title": "t",
                "description": "d",
                "rationale": "r",
                "severity": "warning",
                "check": {"ruff": ["T203"]},
            }
        ],
    }
    repo = _repo(
        tmp_path,
        {
            ".forge/standards/python.yaml": yaml.safe_dump(reviewed),
            "ruff.toml": "line-length = 100\n[lint]\nignore = ['T203']\n",
        },
    )
    proposal = adopt.propose(repo)
    override = proposal.languages["python"].override
    assert override["rules"] == reviewed["rules"]
    assert override["checks"]["lint"]["per_file_ignores"] == {"scripts/**": ["T201"]}
    assert _entries(proposal, "python")[("lint.ignore", "T203")] == "kept"  # their rule


class _FakeRunner:
    """Reports one ruff finding of each code on every changed file, like a linter would."""

    language = "python"

    def __init__(self, codes: list[str]) -> None:
        self.codes = codes

    def run(
        self,
        root: Path,
        files: list[str],
        standards: Standards,
        work: Path,
        allow_exec: bool = False,
    ) -> RunResult:
        result = RunResult(checks_run=["lint"])
        for path in files:
            if "new" in (root / path).read_text():
                result.findings += [_finding("ruff", c, path) for c in self.codes]
        return result


def test_compliance_stops_charging_for_what_the_repo_allows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(compliance, "get_runner", lambda lang: _FakeRunner(["E501", "B008"]))
    repo = _repo(tmp_path, {"pyproject.toml": PYPROJECT, "src/app.py": "x = 1\n"})
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"src/app.py": "x = 'new'\n"})
    before = compliance.check(repo, base, head)
    assert sorted(s.finding.code for s in before.languages[0].new) == ["B008", "E501"]

    proposal = adopt.propose(repo, base)
    _git(repo, "checkout", "-q", "-b", "reviewed", base)
    reviewed = _commit(
        repo,
        {
            ".forge/standards/python.yaml": adopt.to_yaml(
                proposal.languages["python"], proposal.revision
            )
        },
    )
    _git(repo, "checkout", "-q", "main")
    after = compliance.check(repo, reviewed, head, use_merge_base=False)
    # E501 is allowed by the repo's ruff config; B008 is defect tier, so Forge keeps it
    assert [s.finding.code for s in after.languages[0].new] == ["B008"]


def test_lintignore_never_drops_rule_codes_or_other_kinds() -> None:
    std = standards.with_override("python", {"checks": {"lint": {"ignore": ["E", "ALL"]}}})
    assert _flagged(_finding("ruff", "E722", "a.py"), std)  # py.no-bare-except
    assert not _flagged(_finding("ruff", "E501", "a.py"), std)
    assert _flagged(_finding("mypy", "E501", "a.py", kind="type"), std)
    cpp = standards.with_override("cpp", {"checks": {"lint": {"ignore": ["performance-*"]}}})
    assert not _flagged(_finding("clang-tidy", "performance-move-const-arg", "a.cc"), cpp)
    assert _flagged(_finding("clang-tidy", "bugprone-use-after-move", "a.cc"), cpp)
    assert lintignore.covers("E5", "E501", "ruff") and not lintignore.covers("E5", "E501", "x")


def test_requires_python_lower_bound() -> None:
    for spec, want in (
        (">=3.9", 9),
        (">=3.10,<4", 10),
        ("~=3.11", 11),
        ("==3.12.*", 12),
        ("<4", None),
    ):
        assert lintconfig._python_minor(spec) == want


def test_ruff_gets_the_adopted_target_version_and_line_length() -> None:
    lint = standards.with_override(
        "python", {"checks": {"lint": {"line_length": 120, "target_version": "py38"}}}
    ).checks["lint"]
    args = _ruff_config_args(lint)
    assert args[:5] == ["--isolated", "--line-length", "120", "--target-version", "py38"]
    assert "--target-version" not in _ruff_config_args(
        standards.load("python").standards.checks["lint"]
    )
