"""Rust checks fail closed: a rustfmt or cargo clippy run that gave no verdict is a check
that failed to run, never a clean pass."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from forge import standards as standards_mod
from forge.runners import RunResult
from forge.runners import rust as rust_runner
from forge.runners.common import run as run_tool
from forge.runners.rust import RustRunner
from forge.standards import CheckSpec, Standards


def _std(*checks: str, lint_flags: list[str] | None = None) -> Standards:
    std = standards_mod.load("rust").standards.model_copy(deep=True)
    std.checks = {name: std.checks[name] for name in checks}
    if lint_flags is not None:
        std.checks["lint"] = CheckSpec(tool="clippy", flags=lint_flags)
    return std


def _crate(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\n')
    (root / "src" / "lib.rs").write_text("pub fn one() -> u32 {\n    1\n}\n")
    return root


def _proc(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def _message(
    level: str, text: str, code: str | None = None, file: str | None = None, line: int = 1
) -> str:
    spans = [{"file_name": file, "line_start": line, "is_primary": True}] if file else []
    message = {"level": level, "message": text, "code": {"code": code} if code else None,
               "spans": spans}  # fmt: skip
    return json.dumps({"reason": "compiler-message", "message": message})


def _finished(success: bool) -> str:
    return json.dumps({"reason": "build-finished", "success": success})


def _fake(monkeypatch: pytest.MonkeyPatch, rustfmt: Any = None, clippy: Any = None) -> None:
    """Stand in for the tools: each command gets the canned result for its tool."""

    def run(cmd: list[str], cwd: Path, work: Path, *_: Any, **__: Any) -> Any:
        tool = Path(cmd[0]).name
        if tool == "rustfmt":
            return rustfmt
        if tool == "cargo":
            return clippy
        raise AssertionError(f"unexpected command {cmd}")

    monkeypatch.setattr(rust_runner, "run", run)
    monkeypatch.setattr(rust_runner, "which", lambda *names: f"/usr/bin/{names[0]}")
    monkeypatch.setattr(rust_runner, "version_of", lambda *_: "1.97.0")


def _run(tmp_path: Path, std: Standards, allow_exec: bool = False) -> RunResult:
    root = _crate(tmp_path)
    return RustRunner().run(root, ["src/lib.rs"], std, tmp_path / "work", allow_exec)


# ── rustfmt ─────────────────────────────────────────────────────────────────────────────


def test_rustfmt_parse_error_is_no_verdict_not_formatted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stderr = "error: expected expression, found `;`\n --> /repo/src/lib.rs:2:13\n  |\n"
    _fake(monkeypatch, rustfmt=_proc(1, stderr=stderr))
    result = _run(tmp_path, _std("format"))
    assert result.findings == []
    why = result.checks_failed_to_run["format"]
    assert why.startswith("src/lib.rs: error: expected expression")
    assert "/repo/src/lib.rs:2:13" in why


def test_rustfmt_bad_edition_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, rustfmt=_proc(1, stderr="Invalid value for `--edition`\n"))
    result = _run(tmp_path, _std("format"))
    assert result.checks_failed_to_run == {"format": "src/lib.rs: Invalid value for `--edition`"}


def test_rustfmt_other_exit_code_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch, rustfmt=_proc(-9))
    result = _run(tmp_path, _std("format"))
    assert result.checks_failed_to_run == {"format": "src/lib.rs: rustfmt exited -9"}


def test_rustfmt_diff_is_still_a_finding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, rustfmt=_proc(1, stdout="Diff in /repo/src/lib.rs:1:\n-fn x(){}\n"))
    result = _run(tmp_path, _std("format"))
    assert result.checks_failed_to_run == {}
    assert [(f.tool, f.code, f.path) for f in result.findings] == [
        ("rustfmt", "format", "src/lib.rs")
    ]


def test_rustfmt_clean_is_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, rustfmt=_proc(0))
    result = _run(tmp_path, _std("format"))
    assert result.checks_failed_to_run == {}
    assert result.findings == []
    assert result.checks_run == ["format"]


# ── cargo clippy ────────────────────────────────────────────────────────────────────────


def test_clippy_error_at_no_place_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a bad flag from the standards: rustc reports it twice (lib and test targets), cargo 101
    text = "invalid `--cfg` argument: `foo(`"
    stdout = "\n".join([_message("error", text), _message("error", text), _finished(False)])
    _fake(monkeypatch, clippy=_proc(101, stdout, "error: could not compile `demo`\n"))
    result = _run(tmp_path, _std("typecheck", "lint", lint_flags=["--cfg=foo("]), True)
    assert result.findings == []
    assert result.checks_failed_to_run == {"typecheck": f".: {text}", "lint": f".: {text}"}


def test_clippy_failure_after_warnings_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # warnings from one package, then another's build script fails: the rest wasn't checked
    stdout = "\n".join(
        [_message("warning", "unused variable: `x`", "unused_variables", "src/lib.rs", 2),
         _finished(False)]
    )  # fmt: skip
    stderr = "error: failed to run custom build command for `demo v0.1.0`\n"
    _fake(monkeypatch, clippy=_proc(101, stdout, stderr))
    result = _run(tmp_path, _std("typecheck", "lint"), True)
    why = ".: error: failed to run custom build command for `demo v0.1.0`"
    assert result.checks_failed_to_run == {"typecheck": why, "lint": why}
    assert [f.code for f in result.findings] == ["unused_variables"]


def test_clippy_error_in_the_code_is_a_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stdout = "\n".join(
        [_message("error", "mismatched types", "E0308", "src/lib.rs", 2), _finished(False)]
    )
    _fake(monkeypatch, clippy=_proc(101, stdout, "error: could not compile `demo`\n"))
    result = _run(tmp_path, _std("typecheck", "lint"), True)
    assert result.checks_failed_to_run == {}
    assert [(f.kind, f.tool, f.code, f.line) for f in result.findings] == [
        ("type", "rustc", "E0308", 2)
    ]


def test_clippy_warnings_with_exit_zero_are_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warning = _message("warning", "used `unwrap()`", "clippy::unwrap_used", "src/lib.rs", 2)
    _fake(monkeypatch, clippy=_proc(0, "\n".join([warning, warning, _finished(True)])))
    result = _run(tmp_path, _std("typecheck", "lint"), True)
    assert result.checks_failed_to_run == {}
    assert [(f.kind, f.code) for f in result.findings] == [("lint", "clippy::unwrap_used")]


def test_clippy_cargo_failure_with_no_messages_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stderr = "error: the lock file needs to be updated but --locked was passed\n"
    _fake(monkeypatch, clippy=_proc(101, "", stderr))
    result = _run(tmp_path, _std("typecheck", "lint"), True)
    assert set(result.checks_failed_to_run) == {"typecheck", "lint"}
    assert "--locked was passed" in result.checks_failed_to_run["lint"]


@pytest.mark.parametrize(
    ("code", "text"),
    [
        ("E0602", "unknown lint: `clippy::no_such_lint`"),
        ("renamed_and_removed_lints", "lint `clippy::should_assert_eq` has been removed: gone"),
    ],
)
def test_clippy_lint_it_will_not_run_fails_the_lint_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, text: str
) -> None:
    stdout = "\n".join([_message("warning", text, code), _message("warning", text, code),
                        _finished(True)])  # fmt: skip
    _fake(monkeypatch, clippy=_proc(0, stdout))
    result = _run(tmp_path, _std("typecheck", "lint"), True)
    assert result.checks_failed_to_run == {"lint": f".: clippy did not run {text}"}
    assert result.findings == []


def test_clippy_renamed_lint_still_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = "lint `clippy::stutter` has been renamed to `clippy::module_name_repetitions`"
    stdout = "\n".join([_message("warning", text, "renamed_and_removed_lints"), _finished(True)])
    _fake(monkeypatch, clippy=_proc(0, stdout))
    result = _run(tmp_path, _std("typecheck", "lint"), True)
    assert result.checks_failed_to_run == {}


def test_failures_from_several_files_are_all_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _crate(tmp_path)
    (root / "src" / "two.rs").write_text("pub fn two() {}\n")
    _fake(monkeypatch, rustfmt=_proc(1, stderr="error: this file contains an unclosed delimiter"))
    result = RustRunner().run(root, ["src/lib.rs", "src/two.rs"], _std("format"), tmp_path / "w")
    assert result.checks_failed_to_run["format"].splitlines() == [
        "src/lib.rs: error: this file contains an unclosed delimiter",
        "src/two.rs: error: this file contains an unclosed delimiter",
    ]


# ── the real tools, where installed ─────────────────────────────────────────────────────


@pytest.mark.skipif(shutil.which("rustfmt") is None, reason="rustfmt is not installed")
def test_real_rustfmt_parse_error_fails_closed(tmp_path: Path) -> None:
    root = _crate(tmp_path)
    (root / "src" / "lib.rs").write_text("pub fn one() -> u32 {\n    let x = ;\n}\n")
    result = RustRunner().run(root, ["src/lib.rs"], _std("format"), tmp_path / "work")
    assert result.findings == []
    assert "format" in result.checks_failed_to_run


@pytest.mark.skipif(shutil.which("cargo") is None, reason="cargo is not installed")
def test_real_clippy_bad_flag_fails_closed(tmp_path: Path) -> None:
    root = _crate(tmp_path)
    work = tmp_path / "work"
    cargo = shutil.which("cargo")
    assert cargo is not None
    # A cargo proxy in PATH doesn't prove that rustup can select a toolchain in
    # Forge's isolated HOME. Probe Clippy using exactly the runner's environment.
    probe = run_tool([cargo, "clippy", "--version"], root, work, timeout=60)
    std = _std("typecheck", "lint", lint_flags=["--cfg=foo("])
    result = RustRunner().run(root, ["src/lib.rs"], std, work, True)
    assert result.findings == []
    assert set(result.checks_failed_to_run) == {"typecheck", "lint"}
    why = result.checks_failed_to_run["lint"]
    assert why
    assert result.checks_failed_to_run["typecheck"] == why
    if probe.returncode == 0:
        # With a working toolchain, the real malformed flag must be diagnosed.
        assert "--cfg" in why
    else:
        # A tool that cannot even report a version must also fail closed, rather
        # than falsely pass or pretend the malformed flag reached the compiler.
        assert why.startswith(".: ")


def test_clippy_unavailable_rustup_toolchain_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stderr = "error: rustup could not choose a version of cargo to run\n"
    _fake(monkeypatch, clippy=_proc(1, stderr=stderr))
    result = _run(tmp_path, _std("typecheck", "lint", lint_flags=["--cfg=foo("]), True)
    assert result.findings == []
    assert result.checks_failed_to_run == {
        "typecheck": ".: " + stderr.strip(),
        "lint": ".: " + stderr.strip(),
    }
