"""MCP tools: measure a repository and draft its risk profile (see forge.profiling)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import profiling

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("propose_profile", "scan_repo")


def register(server: MCPServer) -> None:
    @server.tool()
    def scan_repo(repo_path: str, rev: str = "HEAD", window_days: int = 365,
                  top: int = 15) -> dict[str, Any]:  # fmt: skip
        """The riskiest-looking files from history alone: bug-fix commits, recent churn,
        how many files use each one, whether a test names it and whether CODEOWNERS covers
        it. Deterministic: "now" is the revision's commit time."""
        scan = profiling.scan(Path(repo_path), rev, window_days)
        return {"revision": scan.revision, "files": len(scan.files),
                "areas": [a.area for a in scan.areas],
                "riskiest": profiling.summary(scan, top)}  # fmt: skip

    @server.tool()
    def propose_profile(
        repo_path: str, rev: str = "HEAD", window_days: int = 365
    ) -> dict[str, Any]:
        """Draft a risk profile: a criticality per area and for files that stand out, each
        with its evidence and a confidence. It's a proposal; a person reviews it and saves
        it as .forge/risk-profile.yaml. Ask about the low-confidence rules first."""
        profile = profiling.propose(profiling.scan(Path(repo_path), rev, window_days))
        return {"profile": profile, "yaml": profiling.to_yaml(profile)}
