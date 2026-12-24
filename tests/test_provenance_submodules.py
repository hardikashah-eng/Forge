"""Provenance on a PR that adds or moves a submodule: the submodule is left out, never a crash.

A submodule's diff is one ``+Subproject commit <sha>`` line, so it used to reach
``git blame``, which has no file to read at a gitlink and exits 128. That traceback ended
``forge score --provenance`` with exit 1 (the code for a blocked gate) and failed the
``provenance_report`` MCP tool.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from forge import cli, provenance
from forge.mcp_tools import provenance as provenance_tool
from tests.test_compliance import _commit, _repo

BASE = "a = 1\n"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                         text=True)  # fmt: skip
    return out.stdout.strip()


def _gitlink(repo: Path, path: str, target: str, message: str, edits: dict[str, str]) -> str:
    """Commit ``edits`` and point the submodule at ``path`` to ``target``.

    No ``git add -A`` here: the submodule has no checkout, so it would stage its removal.
    """
    for rel, text in edits.items():
        (repo / rel).write_text(text, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{target},{path}")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _with_submodule(tmp_path: Path) -> tuple[Path, str, str, str]:
    """(repo, base, a head that adds a submodule and two lines, a head that only bumps it)."""
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.py": BASE}, "base")
    added = _gitlink(repo, "vendor/lib", base, "add a submodule", {"a.py": BASE + "b = 2\nc = 3\n"})
    bumped = _gitlink(repo, "vendor/lib", added, "bump the submodule", {})
    return repo, base, added, bumped


def test_an_added_submodule_is_left_out_and_the_rest_is_attributed(tmp_path: Path) -> None:
    repo, base, added, _ = _with_submodule(tmp_path)

    s = provenance.attribute(repo, base, added, provenance.Sources())

    assert s.lines == 2
    assert dict(s.files) == {"a.py": {"unknown": 2}}


def test_a_submodule_bump_alone_adds_no_lines(tmp_path: Path) -> None:
    repo, _, added, bumped = _with_submodule(tmp_path)

    s = provenance.attribute(repo, added, bumped, provenance.Sources())

    assert (s.lines, dict(s.files)) == (0, {})
    assert provenance.markdown(s) == ""


def test_score_with_provenance_passes_over_a_submodule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, added, _ = _with_submodule(tmp_path)
    args = ["score", "--repo", str(repo), "--base", base, "--head", added, "--only", "complexity"]

    code = cli.main([*args, "--provenance"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Provenance (not scored): 2 added lines" in out
    assert "vendor/lib" not in out


def test_the_mcp_tool_reports_a_submodule_bump(tmp_path: Path) -> None:
    repo, _, added, bumped = _with_submodule(tmp_path)
    tools: dict[str, Callable[..., dict[str, Any]]] = {}

    class Server:
        def tool(self) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
            def keep(fn: Callable[..., Any]) -> Callable[..., Any]:
                tools[fn.__name__] = fn
                return fn

            return keep

    provenance_tool.register(cast(Any, Server()))

    result = tools["provenance_report"](str(repo), added, bumped)

    assert result["provenance"]["lines"] == 0
    assert result["markdown"] == ""
