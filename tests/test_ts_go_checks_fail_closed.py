"""TypeScript and Go checks that exit abnormally are checks that couldn't run, never clean ones.

ESLint exits 2 on a configuration problem (such as a rule the standards name that the pinned
plugins don't have) with nothing on stdout, which used to parse as an empty finding list.
tsc, Prettier and go vet were recorded as run whatever they exited with. In each case the
check looked clean and Compliance passed.
"""

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from forge import compliance, rulecheck
from forge.runners import RunResult
from forge.runners import go as go_runner
from forge.runners import typescript as ts_runner
from forge.runners.go import GoRunner
from forge.runners.typescript import TypeScriptRunner
from tests.test_compliance import _commit, _repo

Answer = tuple[int, str, str]  # returncode, stdout, stderr
Run = Callable[..., subprocess.CompletedProcess[str]]

BIN = Path("/forge-node/node_modules/.bin")
ESLINT_CONFIG = Path("/forge-node/forge-eslint.config.mjs")
UNKNOWN_RULE = (
    "Oops! Something went wrong! :(\n\nESLint: 9.39.1\n\n"
    'TypeError: Key "rules": Key "no-such-rule": Could not find "no-such-rule" in plugin "@".\n'
)
CRASH = "node:internal/process/task_queues:95\n    at process.processTicksAndRejections\n"
VET_DIAGNOSTIC = json.dumps(
    {"example.com/m": {"printf": [{"posn": "/m/a.go:5:24", "message": "wrong type string"}]}},
    indent="\t",  # vet's own layout: the parser looks for a closing brace at a line start
)


def _fake_run(answers: dict[str, Answer]) -> Run:
    """Stand-in for ``run``: each tool, by its command name, gives its canned answer."""

    def fake(
        cmd: list[str], cwd: Path, work: Path, extra: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        name = Path(cmd[0]).name
        key = f"{name} {cmd[1]}" if name == "go" else name
        return subprocess.CompletedProcess(cmd, *answers.get(key, (0, "", "")))

    return fake


def _tsc(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: Answer) -> RunResult:
    monkeypatch.setattr(ts_runner, "run", _fake_run({"tsc": answer}))
    result = RunResult()
    TypeScriptRunner()._tsc(BIN, tmp_path, tmp_path, result, tmp_path)  # noqa: SLF001
    return result


def _eslint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: Answer) -> RunResult:
    monkeypatch.setattr(ts_runner, "run", _fake_run({"eslint": answer}))
    result = RunResult()
    runner = TypeScriptRunner()
    runner._eslint(BIN, ESLINT_CONFIG, tmp_path, tmp_path, ["a.ts"], result, tmp_path)  # noqa: SLF001
    return result


def _prettier(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: Answer) -> RunResult:
    monkeypatch.setattr(ts_runner, "run", _fake_run({"prettier": answer}))
    result = RunResult()
    TypeScriptRunner()._prettier(BIN, tmp_path, tmp_path, ["a.ts"], result, tmp_path)  # noqa: SLF001
    return result


def _vet(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: Answer) -> RunResult:
    monkeypatch.setattr(go_runner, "run", _fake_run({"go vet": answer}))
    result = RunResult()
    GoRunner()._vet("go", tmp_path, tmp_path, ["."], tmp_path, {}, result)  # noqa: SLF001
    return result


# ── tsc ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "answer",
    [
        # No inputs: nothing was type checked.
        (2, "error TS18003: No inputs were found in config file 'tsconfig.json'.\n", ""),
        # An option tsc rejects in tsconfig.json: tsc skips type checking every file.
        (
            2,
            "tsconfig.json(1,21): error TS5069: Option 'declarationDir' cannot be specified "
            "without specifying option 'declaration' or option 'composite'.\n",
            "",
        ),
        (1, "error TS5058: The specified path does not exist: 'tsconfig.json'.\n", ""),
        (1, "", CRASH),  # Node crashed: nothing tsc-shaped was said
        (3, "", ""),  # InvalidProject_OutputsSkipped
        (2, "", ""),  # diagnostics present, yet none given
    ],
)
def test_tsc_that_did_not_type_check_could_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Answer
) -> None:
    result = _tsc(monkeypatch, tmp_path, answer)

    assert "typecheck" not in result.checks_run
    assert result.checks_failed_to_run["typecheck"]
    assert result.findings == []


def test_tsc_type_errors_are_still_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = "a.ts(1,7): error TS2322: Type 'string' is not assignable to type 'number'.\n"

    result = _tsc(monkeypatch, tmp_path, (2, out, ""))

    assert result.checks_run == ["typecheck"]
    assert result.checks_failed_to_run == {}
    assert [(f.code, f.path, f.line) for f in result.findings] == [("TS2322", "a.ts", 1)]


def test_tsc_missing_type_library_is_a_dependency_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = "error TS2688: Cannot find type definition file for 'node'.\n"

    result = _tsc(monkeypatch, tmp_path, (2, out, ""))

    assert result.checks_run == ["typecheck"]
    assert result.checks_failed_to_run == {}
    assert [f.code for f in result.findings] == ["dependency-missing"]


def test_clean_tsc_still_counts_as_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _tsc(monkeypatch, tmp_path, (0, "", ""))

    assert result.checks_run == ["typecheck"]
    assert result.checks_failed_to_run == {}


# ── ESLint ──────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "answer",
    [
        (2, "", UNKNOWN_RULE),  # a rule the standards name that the pinned plugins lack
        (2, "[]", ""),  # abnormal exit, even with parseable output
        (0, "{}", ""),  # output that isn't a list of files
        (1, "", ""),  # "errors found", yet no report
    ],
)
def test_eslint_that_did_not_lint_could_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Answer
) -> None:
    result = _eslint(monkeypatch, tmp_path, answer)

    assert "lint" not in result.checks_run
    assert result.checks_failed_to_run["lint"]
    assert result.findings == []


def test_eslint_failure_reason_names_the_exit_code_when_it_says_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _eslint(monkeypatch, tmp_path, (2, "", ""))

    assert result.checks_failed_to_run["lint"] == "eslint exited 2"


def test_eslint_errors_are_still_findings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = [{"filePath": str(tmp_path / "a.ts"), "messages": [{"ruleId": "no-var", "line": 1}]}]

    result = _eslint(monkeypatch, tmp_path, (1, json.dumps(report), ""))

    assert result.checks_run == ["lint"]
    assert [(f.code, f.path) for f in result.findings] == [("no-var", "a.ts")]


def test_clean_eslint_still_counts_as_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _eslint(monkeypatch, tmp_path, (0, "[]", ""))

    assert result.checks_run == ["lint"]
    assert result.checks_failed_to_run == {}


# ── Prettier ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "answer",
    [
        (2, "Checking formatting...\n", "[error] a.ts: SyntaxError: Expression expected. (1:11)\n"),
        # An invalid config exits 1, like unformatted files, but says only [error].
        (1, "Checking formatting...\n", "[error] Invalid semi value. Expected true or false.\n"),
        (1, "", CRASH),  # "not formatted", yet no file named
        (2, "", ""),
    ],
)
def test_prettier_that_did_not_check_could_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Answer
) -> None:
    result = _prettier(monkeypatch, tmp_path, answer)

    assert "format" not in result.checks_run
    assert result.checks_failed_to_run["format"]
    assert result.findings == []


def test_prettier_unformatted_files_are_still_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    err = "[warn] a.ts\n[warn] Code style issues found in the above file.\n"

    result = _prettier(monkeypatch, tmp_path, (1, "Checking formatting...\n", err))

    assert result.checks_run == ["format"]
    assert [(f.code, f.path) for f in result.findings] == [("format", "a.ts")]


def test_clean_prettier_still_counts_as_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _prettier(monkeypatch, tmp_path, (0, "All matched files use Prettier code style!", ""))

    assert result.checks_run == ["format"]
    assert result.checks_failed_to_run == {}


# ── go vet ──────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "answer",
    [
        (1, "", "go: parsing $GOFLAGS: unknown flag -badflag\n"),
        (2, "", "flag provided but not defined: -badflag\nusage: go vet [build flags]\n"),
        (1, "", "go: go.mod requires go >= 1.99 (running go 1.24.0; GOTOOLCHAIN=local)\n"),
        (1, "", ""),
    ],
)
def test_go_vet_that_did_not_start_could_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Answer
) -> None:
    result = _vet(monkeypatch, tmp_path, answer)

    assert "lint" not in result.checks_run
    assert result.checks_failed_to_run["lint"]


def test_go_vet_failure_reason_names_the_exit_code_when_it_says_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _vet(monkeypatch, tmp_path, (1, "", ""))

    assert result.checks_failed_to_run["lint"] == "go vet exited 1"


@pytest.mark.parametrize("returncode", [0, 1])  # -json exits 0; the docs say non-zero
def test_go_vet_diagnostics_are_still_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, returncode: int
) -> None:
    result = _vet(monkeypatch, tmp_path, (returncode, VET_DIAGNOSTIC, ""))

    assert result.checks_run == ["lint"]
    assert [(f.code, f.path, f.line) for f in result.findings] == [("printf", "/m/a.go", 5)]


@pytest.mark.parametrize(
    "stderr",
    [
        '# example.com/m\nvet: ./a.go:3:23: cannot use "s" as int value in return statement\n',
        "a.go:3:8: cannot find module providing package example.org/x: module lookup disabled\n",
    ],
)
def test_go_vet_on_code_that_does_not_build_is_left_to_the_type_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: str
) -> None:
    result = _vet(monkeypatch, tmp_path, (1, "", stderr))

    assert result.checks_run == ["lint"]
    assert result.checks_failed_to_run == {}


def test_go_vet_failures_in_two_modules_keep_both_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(go_runner, "run", _fake_run({"go vet": (1, "", "go: first\n")}))
    result = RunResult()
    GoRunner()._vet("go", tmp_path, tmp_path, ["."], tmp_path, {}, result)  # noqa: SLF001
    monkeypatch.setattr(go_runner, "run", _fake_run({"go vet": (1, "", "go: second\n")}))
    GoRunner()._vet("go", tmp_path, tmp_path, ["."], tmp_path, {}, result)  # noqa: SLF001

    assert result.checks_failed_to_run["lint"] == "go: first\ngo: second"


# ── End to end ──────────────────────────────────────────────────────────────────────


def _fake_toolchain(tmp_path: Path) -> Path:
    prefix = tmp_path / "toolchain"
    for package, version in (("typescript", "5.9.3"), ("eslint", "9.39.1"), ("prettier", "3.10.3")):
        folder = prefix / "node_modules" / package
        folder.mkdir(parents=True)
        (folder / "package.json").write_text(json.dumps({"version": version}))
    return prefix


def test_eslint_that_could_not_run_fails_the_gate_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = _fake_toolchain(tmp_path)
    monkeypatch.setattr(ts_runner, "toolchain", lambda standards, work: prefix)
    monkeypatch.setattr(ts_runner, "run", _fake_run({"eslint": (2, "", UNKNOWN_RULE)}))
    # Forge's own rules parse with tree-sitter and aren't under test; keep them out of it.
    monkeypatch.setattr(rulecheck, "check", lambda root, files, standards: [])
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/a.ts": "export const a = 1;\n"}, "base")
    head = _commit(repo, {"src/b.ts": "export const b = 2;\n"}, "head")

    verdict = compliance.check(repo, base, head)

    (ts,) = verdict.languages
    assert "lint" not in ts.checks_run
    assert ts.status == "incomplete"
    assert verdict.gate == "block"  # the default on_check_error
    assert any("check could not run (lint" in item for item in verdict.incomplete_evidence)


def test_go_vet_that_could_not_run_fails_the_gate_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(go_runner, "which", lambda *names: names[0])
    monkeypatch.setattr(go_runner, "version_of", lambda cmd, cwd, work: "1.24.0")
    answers = {"go vet": (1, "", "go: parsing $GOFLAGS: unknown flag -badflag\n")}
    monkeypatch.setattr(go_runner, "run", _fake_run(answers))
    repo = _repo(tmp_path)
    go_mod = "module example.com/m\n\ngo 1.22\n"
    base = _commit(repo, {"go.mod": go_mod, "a.go": "package m\n"}, "base")
    head = _commit(repo, {"b.go": "package m\n\nfunc B() int { return 1 }\n"}, "head")

    verdict = compliance.check(repo, base, head)

    (go,) = verdict.languages
    assert "lint" not in go.checks_run
    assert go.status == "incomplete"
    assert verdict.gate == "block"
    assert any("check could not run (lint" in item for item in verdict.incomplete_evidence)
