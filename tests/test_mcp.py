"""The MCP server, driven through a real stdio client the way an agent plugs it in."""

import json
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from forge import mcp_tools  # noqa: E402
from tests.test_compliance import _commit, _repo  # noqa: E402

EXPECTED_TOOLS = {
    "list_languages",
    "check_compliance",
    "check_tests",
    "score_pr",
    "explain_score",
    "score_change_set",
    "list_dimensions",
    "get_formula",
    "verify_specs",
    "list_standards",
    "run_tests",
    "qualify_agent",
    "agent_record",
    "compare_agents",
    "check_agent",
}


async def _session_calls(calls: list[tuple[str, dict[str, Any]]]) -> tuple[set[str], list[Any]]:
    params = StdioServerParameters(command=sys.executable, args=["-m", "forge.mcp_server"])
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = {t.name for t in (await session.list_tools()).tools}
        results = []
        for name, args in calls:
            result = await session.call_tool(name, args)
            assert not result.is_error, result.content
            text = getattr(result.content[0], "text", "")
            results.append(json.loads(text))
        return tools, results


def test_every_tool_is_exposed_and_works(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {"tests/test_a.py": "def test_a() -> None:\n    assert 1 + 1 == 2\n"},
        "base",
    )
    head = _commit(repo, {"tests/test_a.py": "def test_a() -> None:\n    assert True\n"}, "head")

    tools, (langs, tests, formula, dims, standards) = anyio.run(
        _session_calls,
        [
            ("list_languages", {}),
            ("check_tests", {"repo_path": str(repo), "base": base, "head": head}),
            ("get_formula", {"dimension": "compliance"}),
            ("list_dimensions", {}),
            ("list_standards", {"language": "go"}),
        ],
    )
    assert tools >= EXPECTED_TOOLS | mcp_tools.names()
    assert {lang["language"] for lang in langs["languages"]} >= {
        "python", "go", "rust", "typescript", "cpp",
    }  # fmt: skip
    codes = {f["code"] for f in tests["test_integrity"]}
    assert codes == {"assertion-trivial"}
    assert tests["ok"] is False
    assert formula["params"]["version"] == 2
    assert "compliance" in {d["id"] for d in dims["dimensions"]}
    assert "go.race-free" in standards["rules_not_enforced"]
