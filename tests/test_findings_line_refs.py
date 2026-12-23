"""Findings whose message names another line still match after the code moves."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

from forge import compliance
from forge.findings import Finding, split_new


def _ruff_f811(line: int, other: int) -> Finding:
    return Finding(
        kind="lint",
        tool="ruff",
        code="F811",
        path="a.py",
        line=line,
        message=f"Redefinition of unused `os` from line {other}: `os` redefined here",
        snippet="import os",
    )


def _mypy_redef(line: int, other: int, snippet: str = "def f() -> int:") -> Finding:
    return Finding(
        kind="type",
        tool="mypy",
        code="no-redef",
        path="a.py",
        line=line,
        message=f'Name "f" already defined on line {other}',
        snippet=snippet,
    )


def test_ruff_redefinition_that_only_moved_is_not_new() -> None:
    new, existing = split_new([_ruff_f811(2, 1)], [_ruff_f811(5, 4)])
    assert new == []
    assert len(existing) == 1


def test_mypy_redefinition_that_only_moved_is_not_new() -> None:
    new, existing = split_new([_mypy_redef(5, 1)], [_mypy_redef(8, 4)])
    assert new == []
    assert len(existing) == 1


def test_line_ranges_in_messages_are_ignored_too() -> None:
    base = _mypy_redef(5, 1).model_copy(update={"message": "spans lines 3-5"})
    head = _mypy_redef(9, 1).model_copy(update={"message": "spans lines 7-9"})
    new, _ = split_new([base], [head])
    assert new == []


def test_extra_copy_with_shifted_line_refs_is_one_new() -> None:
    new, existing = split_new([_mypy_redef(5, 1)], [_mypy_redef(8, 4), _mypy_redef(12, 4)])
    assert len(new) == 1
    assert len(existing) == 1


def test_redefinition_of_a_different_name_is_still_new() -> None:
    new, _ = split_new([_mypy_redef(5, 1)], [_mypy_redef(8, 4, snippet="def g() -> int:")])
    assert len(new) == 1


def test_other_numbers_in_messages_still_count() -> None:
    def long_line(length: int) -> Finding:
        return Finding(
            kind="lint",
            tool="ruff",
            code="E501",
            path="a.py",
            line=3,
            message=f"Line too long ({length} > 88)",
            snippet="x = 1",
        )

    assert long_line(95).key() != long_line(120).key()


BASE_MOD = "def f() -> int:\n    return 1\n\n\ndef f() -> int:\n    return 2\n"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _commit(repo: Path, text: str, message: str) -> str:
    (repo / "src" / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "pkg" / "mod.py").write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.mark.skipif(importlib.util.find_spec("mypy") is None, reason="mypy is not installed")
def test_moved_redefinition_costs_nothing_end_to_end(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    base = _commit(repo, BASE_MOD, "base")
    head = _commit(repo, "X = 1\n\n\n" + BASE_MOD, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    redefinitions = [s for s in python.new if s.finding.code in ("no-redef", "F811")]
    assert redefinitions == []
    assert python.preexisting >= 1
