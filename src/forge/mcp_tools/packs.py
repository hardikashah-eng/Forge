"""MCP tool: the shipped policy packs and what each checks (forge.packs, forge.packreport)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import packreport, packs

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("list_policy_packs",)


def register(server: MCPServer) -> None:
    """Add ``list_policy_packs`` to the server."""

    @server.tool()
    def list_policy_packs(name: str | None = None, repo_path: str | None = None) -> dict[str, Any]:
        """List the shipped policy packs (MISRA C++:2023, ISO 26262-6), or one pack, with each
        rule's mapped clauses, severity and whether Forge checks it automatically or lists it
        for a reviewer. With ``repo_path``, show each rule's status as that repo's
        .forge/standards file turns the pack on, and the default rules it switched off.
        Turning a pack on is a change to .forge/standards/<language>.yaml that goes through
        review; this tool changes nothing."""
        names = [name] if name else packs.available()
        root = Path(repo_path) if repo_path else None
        try:
            views = [packreport.view(n, root) for n in names]
        except packs.PackError as err:
            return {"error": str(err)}
        return {"packs": [v.model_dump(mode="json") for v in views],
                "markdown": "\n".join(packreport.markdown(v) for v in views)}  # fmt: skip
