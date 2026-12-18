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
    tool_versions: dict[str, str] = Field(default_factory=dict)


class Runner(Protocol):
    language: str

    def run(self, root: Path, files: list[str], standards: Standards, work: Path) -> RunResult: ...


def get_runner(language: str) -> Runner | None:
    if language == "python":
        from forge.runners.python import PythonRunner

        return PythonRunner()
    return None


def read_line(root: Path, path: str, line: int) -> str:
    try:
        lines = (root / path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return lines[line - 1].strip() if 0 < line <= len(lines) else ""
