"""Local, operator-scoped benchmark tools. No registry writes or provider opt-in via MCP."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from forge import gitutil, suite_mine
from forge.commands import bench

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

TOOLS = (
    "discover_benchmarks",
    "prepare_benchmark",
    "estimate_benchmark_cost",
    "run_benchmark",
    "get_qualification_report",
    "requalify_agent",
)


def _root() -> Path:
    if not os.getenv("FORGE_BENCH_REPO"):
        raise ValueError("operator must set FORGE_BENCH_REPO to a trusted local clone")
    return Path(os.environ["FORGE_BENCH_REPO"]).resolve(strict=True)


def _options(limit: int, operation: str, agents: str) -> argparse.Namespace:
    if not 1 <= limit <= 50:
        raise ValueError("MCP limit must be between 1 and 50")
    parser = argparse.ArgumentParser()
    bench.options(parser)
    args = parser.parse_args([])
    args.operation = operation
    args.limit = limit
    args.repo = _root()
    args.agents = agents
    return args


def register(server: MCPServer) -> None:
    @server.tool()
    def discover_benchmarks(limit: int = 10) -> list[str]:
        """List candidate commits in the operator-selected repo before validation."""
        repo = _options(limit, "plan", "nop").repo
        commits = []
        for case in suite_mine.candidates(
            repo, gitutil.resolve(repo, "HEAD"), suite_mine.DEFAULT_TESTS
        ):
            if case.code and case.tests:
                commits.append(case.sha)
                if len(commits) >= limit:
                    break
        return commits

    @server.tool()
    def prepare_benchmark(limit: int = 5) -> dict[str, Any]:
        """Validate and export a pytest suite from the selected local clone."""
        return bench.compare(_options(limit, "prepare", "nop"))

    @server.tool()
    def estimate_benchmark_cost(
        agents: str, limit: int, trials: int, provider_cap: float, budget: float
    ) -> dict[str, Any]:
        """Estimate the upper bound before mining. Does not contact providers."""
        args = _options(limit, "plan", agents)
        args.trials, args.provider_cap, args.budget = trials, provider_cap, budget
        return bench.plan(args, limit)

    @server.tool()
    def run_benchmark(limit: int = 1) -> dict[str, Any]:
        """Run credential-free Harbor calibration controls. Provider access stays CLI-only."""
        return bench.compare(_options(limit, "run", "nop,oracle"))

    @server.tool()
    def get_qualification_report() -> dict[str, Any]:
        """Read only the local report explicitly selected by the operator."""
        if not os.getenv("FORGE_BENCH_REPORT"):
            raise ValueError("set FORGE_BENCH_REPORT to the generated report.json")
        data = json.loads(Path(os.environ["FORGE_BENCH_REPORT"]).read_text())
        return {"agents": data["agents"], "advisory": True}

    @server.tool()
    def requalify_agent(agent: str, limit: int = 1) -> dict[str, Any]:
        """Rerun a local control without altering the approved registry."""
        if agent not in {"nop", "oracle"}:
            raise ValueError("use the CLI to authorize paid agents")
        return bench.compare(_options(limit, "run", agent))
