"""MCP tool: secret-looking values a change adds in data files (see forge.data_secrets)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import data_secrets

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("data_secret_report",)


def register(server: MCPServer) -> None:
    """Add ``data_secret_report`` to the server."""

    @server.tool()
    def data_secret_report(repo_path: str, base: str, head: str = "HEAD") -> dict[str, Any]:
        """Secret-looking values a change adds in data files: notebook outputs and
        sources, .env files and templates, YAML/JSON/TOML fixtures, .har captures and
        config files. Finds known token formats (AWS, GitHub, GitLab, Slack, Stripe live,
        Google, OpenAI, Anthropic, private keys, passwords in URLs) and random values under
        secret-named keys; skips obvious placeholders. Values are never returned, only a
        short preview. Reads git only. Shown, never scored. An agent should replace any
        hit with a placeholder and, if it was real, tell a person to revoke it."""
        report = data_secrets.collect(Path(repo_path), base, head)
        return {
            "summary": data_secrets.summary(report),
            "by_rule": report.by_rule(),
            "added": [s.model_dump() for s in report.added],
            "moved": report.moved,
            "removed": report.removed,
            "skipped": report.skipped,
            "fingerprint": report.fingerprint,
            "markdown": data_secrets.markdown(report),
        }
