"""MCP tool: draft standards from a repository's own linter configs (see forge.adopt)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import adopt, gitutil

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("propose_standards",)


def register(server: MCPServer) -> None:
    @server.tool()
    def propose_standards(repo_path: str, rev: str = "HEAD") -> dict[str, Any]:
        """Read the repo's own linter configs (ruff, ESLint JSON/YAML, golangci-lint,
        clippy, clang-tidy; JavaScript configs are never run) and draft each language's
        .forge/standards override so Forge doesn't flag what the linter deliberately
        allows. Every adopted setting names its source file. Settings that would switch
        off a defect-tier check are marked `review` and left out. It's a proposal: a
        person reviews it and saves it as .forge/standards/<language>.yaml."""
        try:  # git's own reason, not a CalledProcessError naming only the exit status
            gitutil.resolve(Path(repo_path), rev)
        except gitutil.GitError as exc:
            return {"error": str(exc)}
        proposal = adopt.propose(Path(repo_path), rev)
        out = adopt.summary(proposal)
        out["yaml"] = {
            lang: adopt.to_yaml(p, proposal.revision) for lang, p in proposal.languages.items()
        }
        return out
