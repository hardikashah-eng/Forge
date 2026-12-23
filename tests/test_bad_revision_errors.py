"""A --rev that isn't a commit: git's reason in one line, exit 2, not a traceback.

``forge scan-repo``, ``propose-profile``, ``propose-standards`` and ``detect-drift`` (and
their MCP tools) used to raise ``CalledProcessError`` on a typo'd revision, and
``detect-drift`` said there was no reviewed risk profile, sending people to draft one.
An annotated tag used to crash the history scan (it read the tag object's time).
"""

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from forge import cli
from forge.mcp_tools import drift as drift_tools
from forge.mcp_tools import profile as profile_tools
from forge.mcp_tools import standards as standards_tools
from tests.test_profiling import _commit, repo  # noqa: F401 - a fixture

__all__ = ["repo"]

BAD = "no-such-rev"
COMMANDS = ["scan-repo", "propose-profile", "propose-standards", "detect-drift"]


class _Server:
    """Collects the tools a module registers, so they can be called directly."""

    def __init__(self) -> None:
        self.tools: dict[str, Callable[..., dict[str, Any]]] = {}

    def tool(self) -> Callable[[Callable[..., dict[str, Any]]], Callable[..., dict[str, Any]]]:
        def add(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
            self.tools[fn.__name__] = fn
            return fn

        return add


def _tools() -> dict[str, Callable[..., dict[str, Any]]]:
    server = _Server()
    for module in (drift_tools, profile_tools, standards_tools):
        module.register(cast(Any, server))
    return server.tools


def _reviewed(repo: Path) -> None:  # noqa: F811
    profile = "version: 1\ndefault: 0.2\nrules: []\n"
    _commit(repo, 301, "review the risk profile", {".forge/risk-profile.yaml": profile})


@pytest.mark.parametrize("command", COMMANDS)
def test_a_bad_rev_is_one_line_and_exit_2(
    repo: Path,  # noqa: F811
    command: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _reviewed(repo)
    code = cli.main([command, "--repo", str(repo), "--rev", BAD])
    err = capsys.readouterr().err
    assert code == 2
    assert err.startswith("forge: git rev-parse --verify") and BAD in err
    assert "risk-profile" not in err  # not "no reviewed profile" for a typo
    assert not (repo / ".forge" / "risk-profile.proposed.yaml").exists()


@pytest.mark.parametrize("command", COMMANDS)
def test_a_directory_that_isnt_a_checkout(
    tmp_path: Path, command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([command, "--repo", str(tmp_path)]) == 2
    assert "not a git repository" in capsys.readouterr().err


@pytest.mark.parametrize("tool", ["scan_repo", "propose_profile", "propose_standards",
                                  "detect_drift"])  # fmt: skip
def test_mcp_tools_return_gits_reason(repo: Path, tool: str) -> None:  # noqa: F811
    _reviewed(repo)
    out = _tools()[tool](str(repo), BAD)
    assert set(out) == {"error"}
    assert out["error"].startswith("git rev-parse --verify") and BAD in out["error"]


def test_good_revisions_still_work(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    _reviewed(repo)
    assert cli.main(["scan-repo", "--repo", str(repo), "--rev", "HEAD~1", "--json"]) == 0
    assert cli.main(["detect-drift", "--repo", str(repo), "--out", "-"]) == 0
    tools = _tools()
    assert "riskiest" in tools["scan_repo"](str(repo), "HEAD")
    assert "error" not in tools["detect_drift"](str(repo), "HEAD")
    assert "yaml" in tools["propose_standards"](str(repo), "HEAD")


def test_a_commit_without_a_profile_still_says_so(repo: Path) -> None:  # noqa: F811
    # the old message stays for what it means: the revision exists, the profile doesn't
    out = _tools()["detect_drift"](str(repo), "HEAD")
    assert out["error"].startswith("no reviewed .forge/risk-profile.yaml")


def _tag(repo: Path) -> str:  # noqa: F811
    """An annotated release tag on HEAD, the usual kind of --rev for a release review."""
    subprocess.run(["git", "-C", str(repo), "tag", "-a", "v1.0", "-m", "release 1.0"],
                   check=True)  # fmt: skip
    return "v1.0"


def test_an_annotated_tag_scans_its_commit(
    repo: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    _reviewed(repo)
    tag = _tag(repo)
    assert cli.main(["scan-repo", "--repo", str(repo), "--rev", "HEAD", "--json"]) == 0
    at_head = json.loads(capsys.readouterr().out)
    assert cli.main(["scan-repo", "--repo", str(repo), "--rev", tag, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == at_head
    assert cli.main(["propose-profile", "--repo", str(repo), "--rev", tag, "--out", "-"]) == 0
    assert cli.main(["detect-drift", "--repo", str(repo), "--rev", tag, "--out", "-"]) == 0


def test_mcp_tools_take_an_annotated_tag(repo: Path) -> None:  # noqa: F811
    _reviewed(repo)
    tag = _tag(repo)
    tools = _tools()
    assert tools["scan_repo"](str(repo), tag) == tools["scan_repo"](str(repo), "HEAD")
    assert "yaml" in tools["propose_profile"](str(repo), tag)
    assert "error" not in tools["detect_drift"](str(repo), tag)
