"""MCP tool: the ISO 26262-8 clause 11 and ASPICE evidence map (forge.safety_evidence)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from forge import safety_evidence as evidence

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("safety_evidence",)


def register(server: MCPServer) -> None:
    """Add ``safety_evidence`` to the server."""

    @server.tool()
    def safety_evidence(report_path: str | None = None) -> dict[str, Any]:
        """Which field of Forge's qualification records answers each ISO 26262-8 clause 11
        (confidence in software tools) and ASPICE evidence item for a coding agent, and
        which items Forge writes nothing for, with the reason. With report_path, a sealed
        qualification report, also says which of those fields it holds. Reads only."""
        out = evidence.mapping()
        if report_path:
            try:
                out["coverage"] = evidence.coverage(Path(report_path))
            except (OSError, ValueError, ValidationError) as exc:
                return {"error": str(exc)}
        out["markdown"] = evidence.markdown(out.get("coverage"))
        return out
