"""C and C++ checks: clang -fsyntax-only (type check), clang-tidy (lint) and clang-format
(format). All static: nothing is linked or run.

Compiler flags come from the standards file (`toolchain.std`, `checks.typecheck.flags`,
`checks.typecheck.include_dirs`) and from compile_commands.json when the tree has one.
"""

from __future__ import annotations

import re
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
        bad = {rel(root, m["path"]) for line in proc.stderr.splitlines()
               if (m := _DIAG.match(line)) and "clang-format" in (m["code"] or "")}  # fmt: skip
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
            proc = run([clang, "-fsyntax-only", "-fno-color-diagnostics", *lang, *flags, path],
                       root, work)  # fmt: skip
            for line in proc.stderr.splitlines():
                match = _DIAG.match(line)
                if not match or match["level"] == "warning":
                    continue
                found = rel(root, match["path"])
                line_no = int(match["line"])
                missing = "file not found" in match["msg"]
                result.findings.append(
                    Finding(kind="type", tool="clang", code="dependency-missing" if missing
                            else "compile-error", path=found, line=line_no, message=match["msg"],
                            snippet=read_line(root, found, line_no))
                )  # fmt: skip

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
            for line in proc.stdout.splitlines():
                match = _DIAG.match(line)
                if not match or match["code"] in (None, "clang-diagnostic-error"):
                    continue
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
