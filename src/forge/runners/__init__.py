"""Language runners: run a language's pinned checks on a checked-out tree."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from forge.findings import Finding
from forge.standards import Standards


class RunResult(BaseModel):
    findings: list[Finding] = Field(default_factory=list)
    checks_run: list[str] = Field(default_factory=list)
    checks_failed_to_run: dict[str, str] = Field(default_factory=dict)  # check -> reason
    checks_not_supported: list[str] = Field(default_factory=list)
    # Checks that would build or run code from the tree (Rust build scripts and proc
    # macros). They run only with --allow-exec, i.e. in a sandbox job with no secrets.
    checks_need_sandbox: list[str] = Field(default_factory=list)
    tool_versions: dict[str, str] = Field(default_factory=dict)


class Runner(Protocol):
    language: str

    def run(
        self,
        root: Path,
        files: list[str],
        standards: Standards,
        work: Path,
        allow_exec: bool = False,
    ) -> RunResult: ...


def get_runner(language: str) -> Runner | None:
    if language == "python":
        from forge.runners.python import PythonRunner

        return PythonRunner()
    if language == "go":
        from forge.runners.go import GoRunner

        return GoRunner()
    if language == "rust":
        from forge.runners.rust import RustRunner

        return RustRunner()
    if language == "typescript":
        from forge.runners.typescript import TypeScriptRunner

        return TypeScriptRunner()
    if language == "javascript":
        from forge.runners.typescript import JavaScriptRunner

        return JavaScriptRunner()
    if language == "cpp":
        from forge.runners.cpp import CppRunner

        return CppRunner()
    return None


# JavaScript and TypeScript also end lines at U+2028 and U+2029 (ESLint and tsc count them).
_JS_SUFFIXES = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"})


def _source_lines(text: str, path: str) -> list[str]:
    """The file's lines as checkers number them.

    ``str.splitlines`` also breaks at form feeds, vertical tabs, U+001C-U+001E, U+0085,
    U+2028 and U+2029, which Python, Go, Rust and C/C++ checkers don't count as line ends
    (form feeds are common in Python and C): every finding after one got the snippet of a
    line above it, and the snippet is part of the key that tells new findings from old.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if Path(path).suffix.lower() in _JS_SUFFIXES:
        text = text.replace("\u2028", "\n").replace("\u2029", "\n")
    return text.split("\n")


def read_line(root: Path, path: str, line: int) -> str:
    try:
        text = (root / path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = _source_lines(text, path)
    return lines[line - 1].strip() if 0 < line <= len(lines) else ""
