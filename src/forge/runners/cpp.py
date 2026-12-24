"""C and C++ checks: clang -fsyntax-only (type check), clang-tidy (lint) and clang-format
(format). All static: nothing is linked or run.

Compiler flags come from the standards file (`toolchain.std`, `checks.typecheck.flags`,
`checks.typecheck.include_dirs`) and from compile_commands.json when the tree has one.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from forge.findings import Finding
from forge.runners import RunResult, read_line
from forge.runners.common import rel, run, version_of, which
from forge.standards import Standards

_SUPPORTED = {"format", "typecheck", "lint"}
_DIAG = re.compile(
    r"^(?P<path>[^:]+):(?P<line>\d+):\d+: (?P<level>error|warning|fatal error): (?P<msg>.*?)"
    r"(?: \[(?P<code>[\w.,-]+)\])?$"
)
_HEADERS = (".h", ".hh", ".hpp", ".hxx")
# clang-tidy checks Forge always runs, before the ones its standards select or name.
BASE_CHECKS = ("bugprone-*", "performance-*", "clang-analyzer-core.*")


class CppRunner:
    language = "cpp"

    def run(
        self, root: Path, files: list[str], standards: Standards, work: Path,
        allow_exec: bool = False,
    ) -> RunResult:  # fmt: skip
        result = RunResult()
        result.checks_not_supported = sorted(set(standards.checks) - _SUPPORTED)
        if not files:
            return result
        flags = self._flags(root, standards)
        if "format" in standards.checks:
            self._format(root, files, result, work)
        if "typecheck" in standards.checks:
            self._typecheck(root, files, flags, result, work)
        if "lint" in standards.checks:
            self._tidy(root, files, flags, standards, result, work)
        return result

    def _flags(self, root: Path, standards: Standards) -> list[str]:
        spec = standards.checks.get("typecheck")
        std = str(standards.toolchain.get("std", "c++17"))
        flags = [f"-std={std}"]
        if spec is not None:
            flags += [f for f in spec.flags if not f.startswith("-std=")]
            extra = getattr(spec, "include_dirs", None) or []
            flags += [f"-I{root / d}" for d in extra]
        for rule in standards.active_rules():
            flags += [f for f in rule.check.get("compiler_flags", []) if f not in flags]
        flags += [f"-I{root}", f"-I{root / 'include'}", f"-I{root / 'src'}"]
        return flags

    def _format(self, root: Path, files: list[str], result: RunResult, work: Path) -> None:
        tool = which("clang-format", "clang-format-18", "clang-format-19", "clang-format-17")
        if tool is None:
            result.checks_failed_to_run["format"] = "clang-format is not installed"
            return
        result.tool_versions["clang-format"] = version_of([tool, "--version"], root, work)
        result.checks_run.append("format")
        style = "file" if (root / ".clang-format").is_file() else "LLVM"
        proc = run([tool, f"-style={style}", "--dry-run", "--Werror", *files], root, work)
        bad = _format_verdict(proc, root, result)
        for path in sorted(bad):
            result.findings.append(
                Finding(kind="format", tool="clang-format", code="format", path=path, line=0,
                        message="file is not clang-formatted", snippet="")
            )  # fmt: skip

    def _typecheck(
        self, root: Path, files: list[str], flags: list[str], result: RunResult, work: Path
    ) -> None:
        clang = which("clang++", "clang++-18", "clang++-19", "g++")
        if clang is None:
            result.checks_failed_to_run["typecheck"] = "clang++ is not installed"
            return
        result.tool_versions["clang"] = version_of([clang, "--version"], root, work)
        result.checks_run.append("typecheck")
        for path in files:
            lang = ["-x", "c++-header"] if path.endswith(_HEADERS) else []
            # -fdiagnostics-color=never, not -fno-color-diagnostics: g++ (the fallback) takes
            # only the former, and rejecting a flag would leave every file unchecked.
            proc = run([clang, "-fsyntax-only", "-fdiagnostics-color=never", *lang, *flags,
                        path], root, work)  # fmt: skip
            _compile_verdict(proc, root, path, result)

    def _tidy(
        self, root: Path, files: list[str], flags: list[str], standards: Standards,
        result: RunResult, work: Path,
    ) -> None:  # fmt: skip
        tidy = which("clang-tidy", "clang-tidy-18", "clang-tidy-19", "clang-tidy-17")
        if tidy is None:
            result.checks_failed_to_run["lint"] = "clang-tidy is not installed"
            return
        result.tool_versions["clang-tidy"] = version_of([tidy, "--version"], root, work)
        result.checks_run.append("lint")
        checks = sorted({c for r in standards.active_rules() for c in r.codes_for("clang_tidy")})
        spec = standards.checks.get("lint")
        extra = [str(c) for c in getattr(spec, "select", [])] if spec is not None else []
        selected = ",".join(["-*", *BASE_CHECKS, *extra, *checks])
        cdb = ["-p", str(root)] if (root / "compile_commands.json").is_file() else []
        for path in files:
            args = [tidy, "--quiet", f"-checks={selected}", *cdb, path]
            if not cdb:
                lang = ["-x", "c++-header"] if path.endswith(_HEADERS) else []
                args += ["--", *lang, *flags]
            proc = run(args, root, work)
            _tidy_verdict(proc, root, path, result)


# An error at no place in a file: the tool or the compiler command line failed, e.g.
# "error: invalid value 'c++99x' in '-std=c++99x'" or "g++: error: unrecognized
# command-line option". The file wasn't checked as the standards asked.
_UNLOCATED_ERROR = re.compile(r"^(?:[\w.+-]+: )?(?:fatal )?error: ", re.IGNORECASE)
_CARET = re.compile(r"^\s*[\^~]")


def _note_failure(result: RunResult, check: str, why: str) -> None:
    """Record that ``check`` gave no verdict, keeping reasons from earlier files."""
    earlier = result.checks_failed_to_run.get(check)
    if earlier is not None and why in earlier.split("\n"):
        return
    result.checks_failed_to_run[check] = (f"{earlier}\n{why}" if earlier else why)[:500]


def _why(errors: list[str], proc: subprocess.CompletedProcess[str], tool: str) -> str:
    """The reason a run gave no verdict: its errors, else its last line, else its exit code."""
    if errors:
        return "; ".join(dict.fromkeys(errors))
    lines = [x.strip() for x in (proc.stderr + proc.stdout).splitlines() if x.strip()]
    return lines[-1] if lines else f"{tool} exited {proc.returncode}"


def _scan(lines: list[str]) -> tuple[list[re.Match[str]], list[str]]:
    """Split a tool's output into diagnostics at a place in a file and errors at no place."""
    located: list[re.Match[str]] = []
    unlocated: list[str] = []
    for line in lines:
        match = _DIAG.match(line)
        if match is not None:
            located.append(match)
        elif _UNLOCATED_ERROR.match(line):
            unlocated.append(line.strip())
    return located, unlocated


def _compile_verdict(
    proc: subprocess.CompletedProcess[str], root: Path, path: str, result: RunResult
) -> None:
    """Read one ``-fsyntax-only`` run of clang++ or g++.

    Both exit non-zero when they report an error. An error at a place in a file is a verdict
    on the code. An error at no place (a ``-std`` or flag the compiler rejects, a missing
    input) means the file wasn't compiled, so the type check failed to run for it.
    """
    located, unlocated = _scan(proc.stderr.splitlines())
    errors = [m for m in located if m["level"] != "warning"]
    for match in errors:
        found = rel(root, match["path"])
        line_no = int(match["line"])
        missing = "file not found" in match["msg"]
        result.findings.append(
            Finding(kind="type", tool="clang", code="dependency-missing" if missing
                    else "compile-error", path=found, line=line_no, message=match["msg"],
                    snippet=read_line(root, found, line_no))
        )  # fmt: skip
    if unlocated or (proc.returncode != 0 and not errors):
        _note_failure(result, "typecheck", f"{path}: {_why(unlocated, proc, 'the compiler')}")


def _format_lines(stderr: str) -> tuple[list[re.Match[str]], list[str]]:
    """clang-format's diagnostics, and any other line it printed.

    Under each diagnostic it echoes the source line and a caret line; those are skipped,
    and so is the "Error reading <config>" that follows the config's own diagnostic.
    """
    lines = stderr.splitlines()
    echoed = {i + 1 for i, line in enumerate(lines) if _DIAG.match(line)}
    diags: list[re.Match[str]] = []
    other: list[str] = []
    for i, line in enumerate(lines):
        match = _DIAG.match(line)
        if match is not None:
            diags.append(match)
        elif i not in echoed and not _CARET.match(line) and line.strip():
            other.append(line.strip())
    return diags, [x for x in other if not x.startswith("Error reading ")]


def _format_verdict(
    proc: subprocess.CompletedProcess[str], root: Path, result: RunResult
) -> set[str]:
    """Read one ``clang-format --dry-run --Werror`` run; return the files it would change.

    With ``--Werror`` each needed change is an error tagged ``[-Wclang-format-violations]``
    and the exit is non-zero. Any other error (a bad ``.clang-format``, a file it can't
    read) means some or all files weren't checked, so the format check failed to run.
    """
    diags, errors = _format_lines(proc.stderr)
    violations = [m for m in diags if "clang-format" in (m["code"] or "")]
    bad = {rel(root, m["path"]) for m in violations}
    errors[:0] = [f"{rel(root, m['path'])}:{m['line']}: {m['msg']}" for m in diags
                  if m["level"] != "warning" and m not in violations]  # fmt: skip
    if errors or (proc.returncode != 0 and not bad):
        _note_failure(result, "format", _why(errors, proc, "clang-format"))
    return bad


def _tidy_findings(located: list[re.Match[str]], root: Path, result: RunResult) -> None:
    for match in located:
        if match["code"] in (None, "clang-diagnostic-error"):
            continue  # compiler errors are the type check's findings
        found = rel(root, match["path"])
        if found.startswith("/"):
            continue  # system headers
        line_no = int(match["line"])
        for code in (match["code"] or "").split(","):
            result.findings.append(
                Finding(kind="lint", tool="clang-tidy", code=code, path=found,
                        line=line_no, message=match["msg"],
                        snippet=read_line(root, found, line_no))
            )  # fmt: skip


def _tidy_verdict(
    proc: subprocess.CompletedProcess[str], root: Path, path: str, result: RunResult
) -> None:
    """Read one clang-tidy run: its findings, and whether it gave a verdict at all.

    Compiler errors come back as ``clang-diagnostic-error``. One at a place in a file is
    the type check's finding, not a lint one. One at no place (a flag the compiler rejects,
    a missing file) means the file wasn't analysed as the standards asked, and so does a
    non-zero exit with no error anywhere ("no checks enabled", a crash).
    """
    located, unlocated = _scan(proc.stdout.splitlines())
    _tidy_findings(located, root, result)
    errors = any(m["level"] != "warning" for m in located)
    if unlocated or (proc.returncode != 0 and not errors):
        stderr = [x.strip() for x in proc.stderr.splitlines() if x.lower().startswith("error")]
        why = _why(unlocated or stderr[:1], proc, "clang-tidy")
        _note_failure(result, "lint", f"{path}: {why}")
