"""score_pr's ``sarif_paths`` apply to that call only, never to later calls.

The MCP server is long-lived: an agent scores one PR with its scanner reports, then
another PR (or another repo) without any. The second call must not read the first call's
reports.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from forge import mcp_server  # noqa: E402
from forge.gitutil import GitError  # noqa: E402
from tests.test_compliance import _commit, _repo  # noqa: E402
from tests.test_security import BASE, HEAD, _result, _sarif  # noqa: E402


@pytest.fixture
def pr(tmp_path: Path) -> tuple[Path, str, str, Path]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"app/views.py": BASE}, "base")
    head = _commit(repo, {"app/views.py": HEAD}, "head")
    finding = _result("py/command-line-injection", "app/views.py", 5, severity=9.8)
    report = _sarif(tmp_path, "codeql.sarif", "CodeQL", [finding])
    return repo, base, head, report


def _security(result: dict[str, Any]) -> dict[str, Any]:
    card = result["scorecard"]
    return next(d for d in card["dimensions"] if d["id"] == "security")


def _call(repo: Path, base: str, head: str, **extra: Any) -> dict[str, Any]:
    return mcp_server.score_pr(str(repo), base, head, only=["security"], **extra)


def test_reports_do_not_leak_into_the_next_call(
    pr: tuple[Path, str, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head, report = pr
    monkeypatch.delenv("FORGE_SARIF", raising=False)
    first = _security(_call(repo, base, head, sarif_paths=[str(report)]))
    assert (first["score"], first["gate"]) == (40, "block")
    assert "FORGE_SARIF" not in os.environ
    second = _security(_call(repo, base, head))
    assert second["score"] is None and second["gate"] == "pass"
    assert second["incomplete"] == ["no SARIF evidence from CI; security not measured"]


def test_a_deleted_report_from_an_earlier_call_never_blocks(
    pr: tuple[Path, str, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head, report = pr
    monkeypatch.delenv("FORGE_SARIF", raising=False)
    _call(repo, base, head, sarif_paths=[str(report)])
    report.unlink()  # e.g. a temporary file the agent cleaned up
    later = _security(_call(repo, base, head))
    assert later["gate"] == "pass"
    assert not any("missing" in i for i in later["incomplete"])


def test_the_servers_own_reports_apply_and_are_restored(
    pr: tuple[Path, str, str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head, report = pr
    clean = _sarif(tmp_path, "clean.sarif", "Semgrep", [])
    monkeypatch.setenv("FORGE_SARIF", str(report))
    assert _security(_call(repo, base, head))["score"] == 40  # omitted: the server's own
    override = _security(_call(repo, base, head, sarif_paths=[str(clean)]))
    assert (override["score"], override["gate"]) == (0, "pass")
    assert os.environ["FORGE_SARIF"] == str(report)
    assert _security(_call(repo, base, head))["score"] == 40


def test_an_empty_list_means_no_reports_for_that_call(
    pr: tuple[Path, str, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head, report = pr
    monkeypatch.setenv("FORGE_SARIF", str(report))
    none = _security(_call(repo, base, head, sarif_paths=[]))
    assert none["score"] is None and none["gate"] == "pass"
    assert os.environ["FORGE_SARIF"] == str(report)


def test_restored_even_when_scoring_fails(
    pr: tuple[Path, str, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, _, head, report = pr
    monkeypatch.delenv("FORGE_SARIF", raising=False)
    with pytest.raises(GitError):
        _call(repo, "no-such-revision", head, sarif_paths=[str(report)])
    assert "FORGE_SARIF" not in os.environ


def test_over_stdio_a_later_call_sees_no_earlier_reports(
    pr: tuple[Path, str, str, Path],
) -> None:
    """The same, through a real MCP session the way an agent plugs the server in."""
    repo, base, head, report = pr
    env = {k: v for k, v in os.environ.items() if k != "FORGE_SARIF"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "forge.mcp_server"],
                                   env=env)  # fmt: skip
    args = {"repo_path": str(repo), "base": base, "head": head, "only": ["security"]}

    async def session() -> list[dict[str, Any]]:
        out = []
        async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
            await s.initialize()
            for extra in ({"sarif_paths": [str(report)]}, {}):
                result = await s.call_tool("score_pr", {**args, **extra})
                assert not result.is_error, result.content
                out.append(json.loads(getattr(result.content[0], "text", "")))
        return out

    first, second = anyio.run(session)
    assert _security(first)["score"] == 40
    assert _security(second)["score"] is None and _security(second)["gate"] == "pass"
