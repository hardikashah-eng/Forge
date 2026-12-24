"""MCP tool calls that fail on the caller's input say why; crashes stay hidden."""

from pathlib import Path
from typing import Any

import anyio
import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError  # noqa: E402

from forge import mcp_errors, mcp_server, scorecard  # noqa: E402
from forge.gitutil import GitError  # noqa: E402
from tests.test_compliance import _commit, _repo  # noqa: E402


async def _call(name: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Call a tool in-process through an MCP client, as an agent sees the answer."""
    async with Client(mcp_server.server) as client:
        result = await client.call_tool(name, args)
    text = getattr(result.content[0], "text", "") if result.content else ""
    return result.is_error, text


def _error(name: str, args: dict[str, Any]) -> str:
    is_error, text = anyio.run(_call, name, args)
    assert is_error
    return text


def test_a_base_that_does_not_resolve_is_named(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"src/a.py": "x = 1\n"}, "base")

    text = _error("score_pr", {"repo_path": str(repo), "base": "mian"})

    assert text.startswith("Error executing tool score_pr: GitError: ")
    assert "mian" in text


def test_check_tests_outside_a_repository_says_so(tmp_path: Path) -> None:
    text = _error("check_tests", {"repo_path": str(tmp_path), "base": "main"})

    assert "GitError" in text
    assert "not a git repository" in text


def test_a_missing_evidence_file_is_named(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/a.py": "x = 1\n"}, "base")
    missing = tmp_path / "no-such-evidence.json"

    text = _error(
        "score_pr", {"repo_path": str(repo), "base": base, "test_evidence_path": str(missing)}
    )

    assert "FileNotFoundError" in text
    assert str(missing) in text


def test_a_suite_that_is_not_there_is_named(tmp_path: Path) -> None:
    args = {
        "agent_command": "true",
        "name": "bot",
        "version": "1",
        "suite_path": str(tmp_path / "suite"),
        "out_path": str(tmp_path / "out"),
    }

    text = _error("qualify_agent", args)

    assert "SuiteError" in text
    assert "no suite.yaml" in text


def test_a_change_set_member_that_does_not_validate_is_named() -> None:
    text = _error("score_change_set", {"members": [{"name": "api"}], "link": "l"})

    assert "ValidationError" in text
    assert "repo" in text


def test_a_crash_still_hides_its_text(monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*_args: Any, **_kwargs: Any) -> None:
        raise KeyError("internal detail")

    monkeypatch.setattr(scorecard, "score", crash)

    text = _error("score_pr", {"repo_path": "/x", "base": "main"})

    assert text == "Error executing tool score_pr"


def test_call_tool_raises_a_plain_tool_error_for_input_errors(tmp_path: Path) -> None:
    async def call() -> None:
        await mcp_server.server.call_tool(
            "check_tests", {"repo_path": str(tmp_path), "base": "main"}
        )

    with pytest.raises(ToolError) as caught:
        anyio.run(call)

    assert not isinstance(caught.value, UnexpectedToolError)
    assert isinstance(caught.value.__cause__, GitError)


def test_input_error_picks_out_caller_fixable_causes() -> None:
    def wrapped(cause: Exception, kind: type[ToolError] = UnexpectedToolError) -> ToolError:
        exc = kind("Error executing tool t")
        exc.__cause__ = cause
        return exc

    git = GitError("bad revision")
    missing = FileNotFoundError("gone")
    invalid = ValueError("bad value")

    assert mcp_errors.input_error(wrapped(git)) is git
    assert mcp_errors.input_error(wrapped(missing)) is missing
    assert mcp_errors.input_error(wrapped(invalid)) is invalid
    assert mcp_errors.input_error(wrapped(KeyError("k"))) is None
    assert mcp_errors.input_error(wrapped(TypeError("t"))) is None
    assert mcp_errors.input_error(wrapped(git, ToolError)) is None
    assert mcp_errors.input_error(RuntimeError("no cause")) is None


def test_the_forge_server_is_a_forge_server() -> None:
    assert isinstance(mcp_server.server, mcp_errors.ForgeServer)
