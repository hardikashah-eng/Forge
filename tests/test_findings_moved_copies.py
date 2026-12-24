"""A PR that adds a copy of an existing finding above it: the new copy is the one reported."""

import importlib.util
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from forge import compliance, linemap
from forge.findings import Finding, split_new


def _f(line: int, path: str = "a.py") -> Finding:
    return Finding(
        kind="type",
        tool="mypy",
        code="return-value",
        path=path,
        line=line,
        message="Incompatible return value type",
        snippet='return "forge"',
    )


def _map(moves: dict[int, int]) -> Callable[[str, int], int | None]:
    return lambda path, line: moves.get(line)


def test_copy_added_above_is_the_new_one() -> None:
    # Base line 2 moved to 16; the PR's copy sits on line 2.
    new, existing = split_new([_f(2)], [_f(2), _f(16)], _map({2: 16}))
    assert [f.line for f in new] == [2]
    assert [f.line for f in existing] == [16]


def test_copy_added_between_two_old_ones() -> None:
    new, existing = split_new([_f(3), _f(9)], [_f(3), _f(6), _f(12)], _map({3: 3, 9: 12}))
    assert [f.line for f in new] == [6]
    assert [f.line for f in existing] == [3, 12]


def test_copies_the_map_cannot_place_pair_in_line_order() -> None:
    # The old line was edited (no mapping): counts stay right, order decides.
    new, existing = split_new([_f(2)], [_f(2), _f(16)], _map({}))
    assert [f.line for f in new] == [16]
    assert [f.line for f in existing] == [2]


def test_without_a_map_matching_is_unchanged() -> None:
    new, existing = split_new([_f(2)], [_f(2), _f(16)])
    assert [f.line for f in new] == [16]
    assert [f.line for f in existing] == [2]


def test_map_is_not_asked_when_nothing_is_ambiguous() -> None:
    def never(path: str, line: int) -> int | None:
        raise AssertionError("line map asked without a reason")

    new, existing = split_new([_f(2), _f(5)], [_f(7), _f(9)], never)
    assert new == []
    assert len(existing) == 2
    new, existing = split_new([], [_f(7)], never)
    assert [f.line for f in new] == [7]


def test_counts_do_not_depend_on_the_map() -> None:
    base = [_f(1), _f(4)]
    head = [_f(1), _f(2), _f(4), _f(8)]
    for moves in ({}, {1: 2, 4: 8}, {1: 1, 4: 4}, {1: 8, 4: 8}):
        new, existing = split_new(base, head, _map(moves))
        assert (len(new), len(existing)) == (2, 2)


def test_linemap_follows_unchanged_lines(tmp_path: Path) -> None:
    base, head = tmp_path / "base", tmp_path / "head"
    base.mkdir()
    head.mkdir()
    (base / "a.py").write_text("x = 1\ny = 2\nz = 3\n", encoding="utf-8")
    (head / "a.py").write_text("new = 0\nx = 1\ny = 20\nz = 3\n", encoding="utf-8")
    moved_to = linemap.build(base, head)
    assert moved_to("a.py", 1) == 2
    assert moved_to("a.py", 2) is None  # edited
    assert moved_to("a.py", 3) == 4
    assert moved_to("gone.py", 1) is None


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


@pytest.mark.skipif(importlib.util.find_spec("mypy") is None, reason="mypy is not installed")
def test_compliance_reports_the_added_copy_on_its_own_line(tmp_path: Path) -> None:
    body = 'def {name}() -> int:\n    return "forge"\n'
    old = body.format(name="old")
    added = body.format(name="added") + "\n\n" + "# padding\n" * 10 + old
    repo = tmp_path / "repo"
    (repo / "src" / "pkg").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "pkg" / "mod.py").write_text(old, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "pkg" / "mod.py").write_text(added, encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "head")
    head = _git(repo, "rev-parse", "HEAD")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert [(s.finding.code, s.finding.line) for s in python.new] == [("return-value", 2)]
    assert python.preexisting == 1
