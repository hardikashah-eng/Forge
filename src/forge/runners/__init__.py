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
    if language == "cpp":
        from forge.runners.cpp import CppRunner

        return CppRunner()
    return None


def read_line(root: Path, path: str, line: int) -> str:
    try:
        lines = (root / path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return lines[line - 1].strip() if 0 < line <= len(lines) else ""
