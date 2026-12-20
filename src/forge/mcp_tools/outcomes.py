"""MCP tool: the outcome ledger (see forge.outcomes)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import ci_history, outcomes

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("label_outcomes",)


def register(server: MCPServer) -> None:
    @server.tool()
    def label_outcomes(
        repo_path: str,
        head: str = "HEAD",
        window_days: int = 180,
        positives_only: bool = True,
        fixed_forward_days: int = 7,
        ci_history_path: str = "",
    ) -> dict[str, Any]:
        """What happened to each merged PR after it merged: reverted (L1), named as a
        regression's cause (L2), SZZ-traced by a later bug fix (L3), fixed forward by a fix
        within ``fixed_forward_days`` (FF), from git history alone; and broke main (L4) when
        ``ci_history_path`` names a file from `forge ci-history`."""
        ci = ci_history.load(Path(ci_history_path)) if ci_history_path else None
        ledger = outcomes.label(Path(repo_path), head, window_days,
                                fixed_forward_days=fixed_forward_days, ci=ci)  # fmt: skip
        shown = [o for o in ledger if o.labels or not positives_only]
        return {
            "merged_prs": len(ledger),
            "censored": sum(o.censored for o in ledger),
            "outcomes": [o.model_dump(mode="json") for o in shown],
        }
