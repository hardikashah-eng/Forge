"""C++ checks fail closed: a clang++/g++, clang-format or clang-tidy run that gave no verdict
is a check that failed to run, never a clean pass."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from forge import standards as standards_mod
from forge.runners import RunResult
from forge.runners import cpp as cpp_runner
from forge.runners.cpp import CppRunner
from forge.standards import Standards

Fake = subprocess.CompletedProcess[str] | Callable[[list[str]], subprocess.CompletedProcess[str]]

GOOD = "int one() { return 1; }\n"
BROKEN = "int two() { return undefined_name; }\n"


def _std(*checks: str, std: str | None = None) -> Standards:
    out = standards_mod.load("cpp").standards.model_copy(deep=True)
    out.checks = {name: out.checks[name] for name in checks}
    out.rules = []
    if std is not None:
        out.toolchain["std"] = std
    return out


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _proc(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def _fake(
    monkeypatch: pytest.MonkeyPatch,
    compiler: Fake | None = None,
    fmt: Fake | None = None,
    tidy: Fake | None = None,
    compiler_name: str = "clang++",
) -> list[list[str]]:
    """Stand in for the tools: each command gets its tool's canned result. Returns the calls."""
    calls: list[list[str]] = []
    canned = {"clang-format": fmt, "clang-tidy": tidy, compiler_name: compiler}

    def run(cmd: list[str], cwd: Path, work: Path, *_: Any, **__: Any) -> Any:
        calls.append(cmd)
        answer = canned.get(Path(cmd[0]).name)
        if answer is None:
            raise AssertionError(f"unexpected command {cmd}")
        return answer(cmd) if callable(answer) else answer

    def which(*names: str) -> str:
        return f"/usr/bin/{compiler_name if names[-1] == 'g++' else names[0]}"

    monkeypatch.setattr(cpp_runner, "run", run)
    monkeypatch.setattr(cpp_runner, "which", which)
    monkeypatch.setattr(cpp_runner, "version_of", lambda *_: "18.1.3")
    return calls


def _run(tmp_path: Path, std: Standards, files: dict[str, str] | None = None) -> RunResult:
    files = files or {"src/a.cpp": GOOD}
    root = _tree(tmp_path, files)
    sources = [name for name in files if not name.startswith(".")]
    return CppRunner().run(root, sources, std, tmp_path / "work")


# ── type check: clang++ -fsyntax-only, or g++ where only g++ is installed ───────────────


def _gxx(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """g++ 13 as measured: it rejects clang's colour flag before reading any file."""
    if "-fno-color-diagnostics" in cmd:
        return _proc(1, stderr="g++: error: unrecognized command-line option "
                               "'-fno-color-diagnostics'\n")  # fmt: skip
    if cmd[-1] == "src/b.cpp":
        return _proc(1, stderr="src/b.cpp: In function 'int two()':\n"
                               "src/b.cpp:1:20: error: 'undefined_name' was not declared in this "
                               "scope\n")  # fmt: skip
    return _proc(0)


def test_gxx_fallback_checks_the_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake(monkeypatch, compiler=_gxx, compiler_name="g++")
    result = _run(tmp_path, _std("typecheck"), {"src/a.cpp": GOOD, "src/b.cpp": BROKEN})
    assert "typecheck" in result.checks_run
    assert result.checks_failed_to_run == {}
    assert [(f.code, f.path, f.line) for f in result.findings] == [
        ("compile-error", "src/b.cpp", 1)
    ]
    assert all("-fdiagnostics-color=never" in c for c in calls)


def test_compiler_rejecting_a_flag_is_no_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rejected = _proc(1, stderr="g++: error: unrecognized command-line option '-fnope'\n")
    _fake(monkeypatch, compiler=rejected, compiler_name="g++")
    result = _run(tmp_path, _std("typecheck"))
    assert result.findings == []
    assert result.checks_failed_to_run["typecheck"] == (
        "src/a.cpp: g++: error: unrecognized command-line option '-fnope'"
    )


def test_bad_std_is_no_verdict_not_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = (
        "error: invalid value 'c++99x' in '-std=c++99x'\n"
        "note: use 'c++98' or 'c++03' for 'ISO C++ 1998 with amendments' standard\n"
    )
    calls = _fake(monkeypatch, compiler=_proc(1, stderr=stderr))
    result = _run(tmp_path, _std("typecheck", std="c++99x"))
    assert "-std=c++99x" in calls[0]
    assert result.findings == []
    assert result.checks_failed_to_run["typecheck"] == (
        "src/a.cpp: error: invalid value 'c++99x' in '-std=c++99x'"
    )


def test_compiler_failing_silently_is_no_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch, compiler=_proc(139))
    result = _run(tmp_path, _std("typecheck"))
    assert result.checks_failed_to_run["typecheck"] == "src/a.cpp: the compiler exited 139"


def test_located_compile_error_is_a_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stderr = "src/a.cpp:1:20: error: use of undeclared identifier 'undefined_name'\n"
    _fake(monkeypatch, compiler=_proc(1, stderr=stderr))
    result = _run(tmp_path, _std("typecheck"), {"src/a.cpp": BROKEN})
    assert result.checks_failed_to_run == {}
    assert [f.code for f in result.findings] == ["compile-error"]


def test_clean_compile_and_warnings_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = "src/a.cpp:1:5: warning: unused variable 'x' [-Wunused-variable]\n"
    _fake(monkeypatch, compiler=_proc(0, stderr=stderr))
    result = _run(tmp_path, _std("typecheck"))
    assert result.checks_failed_to_run == {}
    assert result.findings == []


def test_reasons_from_several_files_are_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch, compiler=lambda cmd: _proc(1, stderr=f"error: bad {cmd[-1]}\n"))
    result = _run(tmp_path, _std("typecheck"), {"src/a.cpp": GOOD, "src/b.cpp": GOOD})
    assert result.checks_failed_to_run["typecheck"].splitlines() == [
        "src/a.cpp: error: bad src/a.cpp",
        "src/b.cpp: error: bad src/b.cpp",
    ]


# ── format: clang-format --dry-run --Werror ─────────────────────────────────────────────


def _violation(path: str, line: int, source: str) -> str:
    return (
        f"{path}:{line}:5: error: code should be clang-formatted [-Wclang-format-violations]\n"
        f"{source}\n    ^\n"
    )


def test_bad_clang_format_file_is_no_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    stderr = (
        f"{root}/.clang-format:1:1: error: unknown key 'Foo'\nFoo: bar\n^~~\n"
        f"Error reading {root}/.clang-format: Invalid argument\n"
    ) * 2
    _fake(monkeypatch, fmt=_proc(1, stderr=stderr))
    result = _run(tmp_path, _std("format"), {"src/a.cpp": GOOD, ".clang-format": "Foo: bar\n"})
    assert result.findings == []
    assert result.checks_failed_to_run["format"] == ".clang-format:1: unknown key 'Foo'"


def test_violations_are_findings_not_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The echoed source line may itself read like an error (a C++ label named Error).
    stderr = _violation("src/a.cpp", 1, "Error: return 1;") + _violation("src/a.cpp", 2, "")
    _fake(monkeypatch, fmt=_proc(1, stderr=stderr))
    result = _run(tmp_path, _std("format"))
    assert result.checks_failed_to_run == {}
    assert [(f.code, f.path) for f in result.findings] == [("format", "src/a.cpp")]


def test_unreadable_file_beside_violations_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stderr = _violation("src/a.cpp", 1, "int x=1;") + "No such file or directory\n"
    _fake(monkeypatch, fmt=_proc(1, stderr=stderr))
    result = _run(tmp_path, _std("format"), {"src/a.cpp": GOOD, "src/b.cpp": GOOD})
    assert [f.path for f in result.findings] == ["src/a.cpp"]
    assert result.checks_failed_to_run["format"] == "No such file or directory"


def test_format_failing_silently_is_no_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch, fmt=_proc(1))
    result = _run(tmp_path, _std("format"))
    assert result.checks_failed_to_run["format"] == "clang-format exited 1"


def test_formatted_files_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, fmt=_proc(0))
    result = _run(tmp_path, _std("format"))
    assert result.checks_failed_to_run == {}
    assert result.findings == []


# ── lint: clang-tidy ────────────────────────────────────────────────────────────────────

TIDY_WARNING = (
    "{root}/src/a.cpp:1:22: warning: an assignment within an 'if' condition is bug-prone "
    "[bugprone-assignment-in-if-condition]\n"
)


def test_tidy_missing_input_is_no_verdict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stdout = (
        "error: no input files [clang-diagnostic-error]\n"
        "error: no such file or directory: 'src/a.cpp' [clang-diagnostic-error]\n"
    )
    _fake(monkeypatch, tidy=_proc(1, stdout, "Error while processing src/a.cpp.\n"))
    result = _run(tmp_path, _std("lint"))
    assert result.findings == []
    assert result.checks_failed_to_run["lint"] == (
        "src/a.cpp: error: no input files [clang-diagnostic-error]; "
        "error: no such file or directory: 'src/a.cpp' [clang-diagnostic-error]"
    )


def test_tidy_rejected_flag_keeps_findings_and_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    stdout = (
        "error: invalid value 'c++99x' in '-std=c++99x' [clang-diagnostic-error]\n"
        "note: use 'c++17' for 'ISO C++ 2017 with amendments' standard\n"
        + TIDY_WARNING.format(root=root)
    )
    _fake(monkeypatch, tidy=_proc(1, stdout, "Error while processing src/a.cpp.\n"))
    result = _run(tmp_path, _std("lint", std="c++99x"))
    assert [f.code for f in result.findings] == ["bugprone-assignment-in-if-condition"]
    assert result.checks_failed_to_run["lint"] == (
        "src/a.cpp: error: invalid value 'c++99x' in '-std=c++99x' [clang-diagnostic-error]"
    )


def test_tidy_exiting_with_no_diagnostics_is_no_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch, tidy=_proc(1, "", "Error: no checks enabled.\nUSAGE: clang-tidy [opts]\n"))
    result = _run(tmp_path, _std("lint"))
    assert result.checks_failed_to_run["lint"] == "src/a.cpp: Error: no checks enabled."


def test_tidy_located_compile_error_is_the_type_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    stdout = f"{root}/src/a.cpp:1:20: error: undeclared identifier [clang-diagnostic-error]\n"
    _fake(monkeypatch, tidy=_proc(1, stdout, "Error while processing src/a.cpp.\n"))
    result = _run(tmp_path, _std("lint"), {"src/a.cpp": BROKEN})
    assert result.checks_failed_to_run == {}
    assert result.findings == []


def test_tidy_warnings_are_findings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake(monkeypatch, tidy=_proc(0, TIDY_WARNING.format(root=tmp_path / "repo")))
    result = _run(tmp_path, _std("lint"))
    assert result.checks_failed_to_run == {}
    assert [(f.code, f.path, f.line) for f in result.findings] == [
        ("bugprone-assignment-in-if-condition", "src/a.cpp", 1)
    ]


# ── the real tools, where installed ─────────────────────────────────────────────────────


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ is not installed")
def test_real_gxx_finds_the_compile_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cpp_runner, "which", lambda *names: shutil.which("g++"))
    result = _run(tmp_path, _std("typecheck"), {"src/a.cpp": GOOD, "src/b.cpp": BROKEN})
    assert result.checks_failed_to_run == {}
    assert [(f.code, f.path) for f in result.findings] == [("compile-error", "src/b.cpp")]


@pytest.mark.skipif(shutil.which("clang++") is None, reason="clang++ is not installed")
def test_real_clang_bad_std_fails_closed(tmp_path: Path) -> None:
    result = _run(tmp_path, _std("typecheck", std="c++99x"))
    assert "c++99x" in result.checks_failed_to_run["typecheck"]


@pytest.mark.skipif(shutil.which("clang-format") is None, reason="clang-format is not installed")
def test_real_clang_format_bad_config_fails_closed(tmp_path: Path) -> None:
    files = {"src/a.cpp": "int one() { return 1; }\n", ".clang-format": "Foo: bar\n"}
    result = _run(tmp_path, _std("format"), files)
    assert result.findings == []
    assert "unknown key 'Foo'" in result.checks_failed_to_run["format"]
