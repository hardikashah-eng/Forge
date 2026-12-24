"""MCP tool: mutation testing on the changed lines (see forge.mutation)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import mutation, outpath
from forge.context import open_context

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = ("mutation_report",)


def register(server: MCPServer) -> None:
    @server.tool()
    def mutation_report(
        repo_path: str,
        base: str,
        head: str = "HEAD",
        out_path: str | None = None,
        max_mutants: int = 50,
        per_line: int = 1,
    ) -> dict[str, Any]:
        """Mutation testing on the Python lines the change adds or modifies: small breaks
        (``<`` to ``<=``, ``and`` to ``or``, a negated condition…) and whether the tests
        catch each one. Lists surviving mutants and new tests that catch nothing.

        Runs the repo's tests once per mutant on this machine, without the gate's sandbox
        user, so treat it as a local preview. Shown, never scored. With ``out_path``
        (relative paths are taken from the repo), writes the evidence file that
        ``forge score --mutation-evidence`` reads; ``evidence_path`` is where it went.
        """
        budget = mutation.Budget(max_mutants=max(1, max_mutants), per_line=max(1, per_line))
        with open_context(Path(repo_path), base, head) as ctx:
            evidence = mutation.collect(ctx, budget=budget)
        written = outpath.resolve(repo_path, out_path) if out_path else None
        if written:
            written.write_text(evidence.model_dump_json(indent=2), encoding="utf-8")
        return {
            "status": evidence.status,
            "score": evidence.score,
            "summary": mutation.summary(evidence),
            "surviving": [
                {
                    "where": f"{m.path}:{m.line}",
                    "operator": m.operator,
                    "original": m.original,
                    "replacement": m.replacement,
                }
                for m in evidence.surviving()
            ],
            "new_tests_killing_nothing": evidence.new_tests_killing_nothing,
            "fingerprint": evidence.fingerprint,
            "markdown": mutation.markdown(evidence),
            "evidence_path": str(written) if written else None,
        }
