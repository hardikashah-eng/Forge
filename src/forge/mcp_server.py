"""MCP server exposing Forge to any coding agent.

Every agent that calls these tools gets the same answer for the same revisions: the
scores depend only on the git trees, the reviewed standards and the pinned tools.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from forge import compliance, report, scorecard
from forge import spec as spec_mod
from forge import standards as std_mod

server: MCPServer = MCPServer(
    "forge",
    instructions=(
        "Forge scores pull requests deterministically. Call score_pr before opening a PR "
        "to see the exact scorecard CI will compute, and explain_score to see what drove "
        "a dimension. Fix the findings instead of adding fluff; the formulas are locked."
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
def score_pr(
    repo_path: str,
    base: str,
    head: str = "HEAD",
    policy_ref: str | None = None,
    only: list[str] | None = None,
) -> dict[str, Any]:
    """Score every scorecard dimension for a change and apply the gates.

    Returns the scorecard (each dimension's score, gate, signals and items, plus one
    fingerprint) and the Markdown that Forge posts on the PR. The result is the same for
    every agent that asks.
    """
    card = scorecard.score(Path(repo_path), base, head, policy_ref=policy_ref, only=only)
    return {"scorecard": card.model_dump(mode="json"), "markdown": report.scorecard_markdown(card)}


@server.tool()
def explain_score(
    repo_path: str,
    dimension: str,
    base: str,
    head: str = "HEAD",
    policy_ref: str | None = None,
    include_formula: bool = False,
) -> dict[str, Any]:
    """Explain one dimension's score: each signal's measured value, its good and bad
    anchors, weight, normalized value and the points it moved, plus the items behind it
    and the locked spec that defines the formula."""
    card = scorecard.score(Path(repo_path), base, head, policy_ref=policy_ref, only=[dimension])
    result = card.dimension(dimension)
    if result is None:
        return {"error": f"{dimension} is unknown or disabled; have {scorecard.available()}"}
    out: dict[str, Any] = {
        "result": result.model_dump(mode="json"),
        "markdown": report.explain_markdown(result, heading="##"),
    }
    if include_formula and result.spec_path:
        out["formula"] = spec_mod.read_bytes(result.spec_path).decode("utf-8")
    return out


@server.tool()
def list_standards(language: str, repo_path: str | None = None) -> dict[str, Any]:
    """Show the checks and active best-practice rules for a language, with their rationale."""
    loaded = std_mod.load(language, Path(repo_path) if repo_path else None)
    return loaded.model_dump(mode="json")


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
