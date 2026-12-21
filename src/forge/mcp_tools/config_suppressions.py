"""MCP tool: settings a PR loosens in tool configs (see forge.config_suppressions)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import config_suppressions

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("config_suppression_report",)


def register(server: MCPServer) -> None:
    @server.tool()
    def config_suppression_report(
        repo_path: str, base: str, head: str = "HEAD", merge_base: bool = True
    ) -> dict[str, Any]:
        """Settings the change loosens in the tool configs it edits: rules switched off
        (ruff/flake8 ignores and per-file-ignores, ESLint rules set to "off", .clang-tidy
        "-check" entries, golangci-lint disables and exclude rules, Cargo lints set to
        "allow", Bandit skips), strictness relaxed (tsconfig "strict", mypy flags and
        ignore_errors, pyright modes) and limits raised.

        Each item says whether Forge's own Compliance run reads that setting. Reads git
        only and runs nothing from the change. Shown, never scored or gated.
        """
        report = config_suppressions.collect(Path(repo_path), base, head, merge_base=merge_base)
        return {
            "summary": config_suppressions.summary(report),
            "loosened": [item.model_dump() for item in report.loosened],
            "tightened": report.tightened,
            "moved": report.moved,
            "not_read": [item.model_dump() for item in report.not_read],
            "markdown": config_suppressions.markdown(report),
        }
