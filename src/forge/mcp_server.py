"""MCP server exposing Forge to any coding agent.

Every agent that calls these tools gets the same answer for the same revisions: the
scores depend only on the git trees, the reviewed standards and the pinned tools.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from forge import compliance, report
from forge import standards as std_mod

server: MCPServer = MCPServer(
    "forge",
    instructions=(
        "Forge scores pull requests deterministically. Call check_compliance before opening "
        "a PR to see the exact score CI will compute, then fix new lint, type and format "
        "findings instead of adding fluff."
    ),
)


@server.tool()
def check_compliance(
    repo_path: str, base: str, head: str = "HEAD", policy_ref: str | None = None
) -> dict[str, Any]:
    """Score new lint, type, format and test-integrity failures between two revisions.

    ``base`` is the target branch (its tip supplies the standards and policy unless
    ``policy_ref`` names another trusted revision). Returns the verdict (score, gate,
    findings by tier, incomplete evidence, fingerprint) and a Markdown report.
    """
    verdict = compliance.check(Path(repo_path), base, head, policy_ref=policy_ref)
    return {"verdict": verdict.model_dump(mode="json"), "markdown": report.markdown(verdict)}


@server.tool()
def list_standards(language: str, repo_path: str | None = None) -> dict[str, Any]:
    """Show the checks and active best-practice rules for a language, with their rationale."""
    loaded = std_mod.load(language, Path(repo_path) if repo_path else None)
    return loaded.model_dump(mode="json")


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
