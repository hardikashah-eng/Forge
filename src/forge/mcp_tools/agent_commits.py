"""MCP tool: which commits in a change an agent made (see forge.agent_commits)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import agent_commits as found
from forge.commands.agent_commits import identities

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("agent_commits",)


def register(server: MCPServer) -> None:
    @server.tool()
    def agent_commits(
        repo_path: str,
        base: str,
        head: str = "HEAD",
        rescore: bool = False,
        max_scores: int = 20,
        identities_path: str | None = None,
    ) -> dict[str, Any]:
        """Which commits in the change an agent made: agent, mixed (a person's commit with an
        agent co-author or agent-written lines on record), bot or unknown, each with its
        evidence (commit identity, Co-authored-by and Forge-Agent trailers, Agent Trace and
        Git AI records). With ``rescore``, Compliance after each agent commit and its parent,
        and the findings that commit added. Shown, never scored."""
        repo = Path(repo_path)
        extra = identities(repo, base, Path(identities_path) if identities_path else None)
        report = found.classify(repo, base, head, identities=extra)
        if rescore:
            found.rescore(repo, report, base, max(1, max_scores))
        return {"counts": report.counts(), "report": report.model_dump(mode="json"),
                "markdown": found.markdown(report)}  # fmt: skip
