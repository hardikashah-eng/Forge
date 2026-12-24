"""MCP tool: which SARIF findings are new in a PR, from a scan of its base (forge.sarifbase)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import gitutil, sarifbase

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("sarif_baseline",)


def register(server: MCPServer) -> None:
    """Add ``sarif_baseline`` to the server."""

    @server.tool()
    def sarif_baseline(repo_path: str, base: str, base_sarif: list[str], head_sarif: list[str],
                       head: str = "HEAD", merge_base: bool = True) -> dict[str, Any]:  # fmt: skip
        """Compare trusted SARIF reports of a PR's head with reports of its base (the merge
        base by default) from the same scanner job. Returns findings new on lines the PR
        didn't touch (Security's line rule misses them), findings Security counts that were
        already on the base, fixed findings, and whether each report states the commit it
        scanned. Shown only: it never changes a score, a gate or the fingerprint."""
        repo = Path(repo_path)
        try:
            target = gitutil.resolve(repo, base)
            start = gitutil.merge_base(repo, target, gitutil.resolve(repo, head))
            result = sarifbase.compare(repo, start if merge_base else target, head,
                                       [Path(p) for p in base_sarif],
                                       [Path(p) for p in head_sarif])  # fmt: skip
        except (sarifbase.ReportError, gitutil.GitError) as exc:
            return {"error": str(exc)}
        return {**result.model_dump(), "markdown": sarifbase.markdown(result)}
