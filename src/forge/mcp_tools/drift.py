"""MCP tool: where the reviewed risk profile has drifted from the history (forge.drift)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import drift, gitutil, profiling

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("detect_drift",)


def register(server: MCPServer) -> None:
    """Add ``detect_drift`` to the server."""

    @server.tool()
    def detect_drift(repo_path: str, rev: str = "HEAD", window_days: int = 365,
                     threshold: float = 0.2) -> dict[str, Any]:  # fmt: skip
        """Compare the reviewed .forge/risk-profile.yaml at a revision with a fresh draft and
        with PRs reverted or regression-linked since the profile last changed. Returns hot
        spots, reverted low-rated files, cooled areas (report only) and stale rules, plus a
        proposed profile with raises applied. A person reviews the proposal; nothing changes
        the live profile."""
        try:  # else a bad revision reads as "no reviewed profile" below
            commit = gitutil.resolve(Path(repo_path), rev)  # an annotated tag: its commit
        except gitutil.GitError as exc:
            return {"error": str(exc)}
        result = drift.detect(Path(repo_path), commit, window_days, threshold=threshold)
        if result is None:
            return {"error": "no reviewed .forge/risk-profile.yaml at this revision; "
                             "use propose_profile first"}  # fmt: skip
        return {**result.model_dump(exclude={"profile"}), "markdown": drift.markdown(result),
                "yaml": profiling.to_yaml(result.profile, drift.HEAD)}  # fmt: skip
