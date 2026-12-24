"""MCP tool: per-test coverage map (see forge.covmap)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import covmap, mutation, outpath
from forge.context import open_context

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("coverage_map",)


def register(server: MCPServer) -> None:
    @server.tool()
    def coverage_map(
        repo_path: str, base: str, head: str = "HEAD", out_path: str | None = None
    ) -> dict[str, Any]:
        """Which lines of the repo's Python code each test executes, per pytest node id,
        and which changed lines no test executes. Runs the repo's tests once on this
        machine, without the gate's sandbox user, so treat it as a local preview. Shown,
        never scored. With ``out_path`` (relative paths are taken from the repo), writes
        the map that ``forge mutate --coverage-map`` reads; ``evidence_path`` is where
        it went.
        """
        with open_context(Path(repo_path), base, head) as ctx:
            cmap = covmap.collect(ctx)
            changed, _ = mutation.targets(ctx)
        written = outpath.resolve(repo_path, out_path) if out_path else None
        if written:
            written.write_text(cmap.model_dump_json(indent=2), encoding="utf-8")
        executed = cmap.executed()
        return {
            "status": cmap.status,
            "summary": covmap.summary(cmap),
            "tests": len(cmap.tests),
            "changed_lines": cmap.changed_lines,
            "changed_executed": cmap.changed_executed,
            "changed_not_executed": {
                path: sorted(lines - executed.get(path, set()))
                for path, lines in sorted(changed.items())
                if lines - executed.get(path, set())
            },
            "spawned": [t.node_id for t in cmap.tests if t.spawned],
            "not_measured": cmap.not_measured,
            "fingerprint": cmap.fingerprint,
            "evidence_path": str(written) if written else None,
        }
