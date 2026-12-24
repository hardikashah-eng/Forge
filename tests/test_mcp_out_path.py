"""MCP tools that write a file (``out_path``) write it in the repo, not wherever the
server happened to start, and say where they wrote it as an absolute path."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

pytest.importorskip("mcp")

from forge import mcp_server, outpath, testrun  # noqa: E402
from forge.mcp_tools import coverage_map, mutation  # noqa: E402
from tests.test_compliance import _commit, _repo  # noqa: E402

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
LIB_TEST = "from lib import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n"


class _Tools:
    """Stands in for the MCP server: keeps the functions a tool module registers."""

    def __init__(self) -> None:
        self.tools: dict[str, Callable[..., dict[str, Any]]] = {}

    def tool(self) -> Callable[[Callable[..., dict[str, Any]]], Callable[..., dict[str, Any]]]:
        def keep(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
            self.tools[fn.__name__] = fn
            return fn

        return keep


def _tool(module: Any, name: str) -> Callable[..., dict[str, Any]]:
    tools = _Tools()
    module.register(cast(Any, tools))
    return tools.tools[name]


@pytest.fixture
def pr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str, str, Path]:
    """A Python PR, with the server's working directory somewhere else."""
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": LIB_TEST}, "base")
    head = _commit(repo, {"lib.py": LIB.replace("a + b", "b + a")}, "head")
    elsewhere = tmp_path / "server-cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    return repo, base, head, elsewhere


def test_relative_paths_are_taken_from_the_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    assert outpath.resolve(str(repo), "out/e.json") == repo.resolve() / "out" / "e.json"
    assert outpath.resolve(str(repo), "/abs/e.json") == Path("/abs/e.json")
    assert outpath.resolve(str(repo), "~/e.json") == Path.home() / "e.json"


def test_run_tests_writes_the_evidence_in_the_repo(pr: tuple[Path, str, str, Path]) -> None:
    repo, base, head, elsewhere = pr
    out = mcp_server.run_tests(str(repo), base, head, out_path="evidence.json")
    assert out["evidence_path"] == str(repo.resolve() / "evidence.json")
    assert not (elsewhere / "evidence.json").exists()
    evidence = testrun.load(Path(out["evidence_path"]))
    assert evidence.fingerprint == out["fingerprint"]


def test_an_absolute_out_path_is_used_as_given(
    pr: tuple[Path, str, str, Path], tmp_path: Path
) -> None:
    repo, base, head, _ = pr
    target = tmp_path / "kept" / "evidence.json"
    target.parent.mkdir()
    out = mcp_server.run_tests(str(repo), base, head, out_path=str(target))
    assert out["evidence_path"] == str(target)
    assert target.exists()


def test_no_out_path_writes_nothing(pr: tuple[Path, str, str, Path]) -> None:
    repo, base, head, elsewhere = pr
    out = mcp_server.run_tests(str(repo), base, head)
    assert out["evidence_path"] is None
    assert list(elsewhere.iterdir()) == []


def test_coverage_map_writes_the_map_in_the_repo(pr: tuple[Path, str, str, Path]) -> None:
    repo, base, head, elsewhere = pr
    out = _tool(coverage_map, "coverage_map")(str(repo), base, head, out_path="cov.json")
    assert out["evidence_path"] == str(repo.resolve() / "cov.json")
    assert not (elsewhere / "cov.json").exists()
    assert json.loads(Path(out["evidence_path"]).read_text())["fingerprint"] == out["fingerprint"]


def test_mutation_report_writes_the_evidence_in_the_repo(pr: tuple[Path, str, str, Path]) -> None:
    repo, base, head, elsewhere = pr
    report = _tool(mutation, "mutation_report")
    out = report(str(repo), base, head, out_path="mut.json", max_mutants=2)
    assert out["evidence_path"] == str(repo.resolve() / "mut.json")
    assert not (elsewhere / "mut.json").exists()
    assert json.loads(Path(out["evidence_path"]).read_text())["fingerprint"] == out["fingerprint"]
