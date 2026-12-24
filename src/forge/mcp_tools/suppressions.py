"""MCP tool: inline suppressions a change adds (see forge.suppressions)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import suppressions

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("suppression_report",)


def register(server: MCPServer) -> None:
    @server.tool()
    def suppression_report(repo_path: str, base: str, head: str = "HEAD") -> dict[str, Any]:
        """The inline suppressions a change adds: ``# noqa``, ``# type: ignore``,
        ``// eslint-disable``, ``@ts-ignore``, ``//nolint``, ``#[allow(...)]``, ``NOLINT``,
        ``# nosec``, ``nosemgrep``, ``NOSONAR`` and lines added to scanner ignore files.

        Each one hides findings from a linter, type checker or scanner, so the Compliance
        and Security scores can't see them. Lists where, which rules (or "blanket" when it
        names none) and the reason written beside it. Reads git only. Shown, never scored.
        An agent should give every suppression it adds a rule code and a reason, or fix
        the finding instead.
        """
        report = suppressions.collect(Path(repo_path), base, head)
        return {
            "summary": suppressions.summary(report),
            "by_category": report.by_category(),
            "added": [s.model_dump() for s in report.added],
            "removed": report.removed,
            "moved": report.moved,
            "skipped": report.skipped,
            "fingerprint": report.fingerprint,
            "markdown": suppressions.markdown(report),
        }
