"""MCP tool: who wrote each added line (see forge.provenance)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import gitutil, provenance

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("provenance_report",)


def register(server: MCPServer) -> None:
    @server.tool()
    def provenance_report(
        repo_path: str, base: str, head: str = "HEAD", agent_trace_paths: list[str] | None = None
    ) -> dict[str, Any]:
        """Who wrote each line the change adds: AI, human, mixed or unknown, per file and
        per agent, from Agent Trace records and Git AI notes. Shown, never scored."""
        repo = Path(repo_path)
        merge_base = gitutil.merge_base(
            repo, gitutil.resolve(repo, base), gitutil.resolve(repo, head)
        )
        sources = provenance.load_files([Path(p) for p in agent_trace_paths or []])
        provenance.load_notes(repo, provenance.commits(repo, merge_base, head), sources=sources)
        summary = provenance.attribute(repo, merge_base, head, sources)
        return {"provenance": summary.as_dict(), "markdown": provenance.markdown(summary)}
