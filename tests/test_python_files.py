"""Paths named ``*.py`` that aren't readable files don't stop the score.

A directory can be called ``x.py`` (a vendored project), and a committed symlink can
point at a directory or at nothing. ``rglob("*.py")`` yields all of them; the
dimensions that read every Python file in the tree used to raise on them, which stopped
``forge score`` and the gate with a traceback.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from forge import pyast, scorecard
from tests.test_compliance import _commit, _git, _repo

MOD = "def area(width: int, height: int) -> int:\n    return width * height\n"
CALLER = "from pkg.mod import area\n\n\ndef floor() -> int:\n    return area(2, 3)\n"
# A changed signature, a new public function and a copy of the old body, so Breaks,
# Scope and Reusability all reach the code that reads every file in the tree.
CHANGED = (
    "def area(width: int) -> int:\n    return width * width\n\n\n"
    "def volume(width: int, height: int, depth: int) -> int:\n"
    "    total = width * height\n    return total * depth\n"
)
DIMENSIONS = ["risk", "breaks", "scope", "reusability", "structure"]


def _base(tmp_path: Path) -> tuple[Path, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {"src/pkg/__init__.py": "", "src/pkg/mod.py": MOD, "src/pkg/use.py": CALLER},
        "base",
    )
    return repo, base


def _link(repo: Path, rel: str, target: str, message: str) -> str:
    os.symlink(target, repo / rel)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _commit(repo, {"src/pkg/mod.py": CHANGED}, "change")


@pytest.mark.parametrize("dimension", DIMENSIONS)
def test_directory_named_like_a_python_file(tmp_path: Path, dimension: str) -> None:
    plain, plain_base = _base(tmp_path / "plain")
    plain_head = _commit(plain, {"src/pkg/mod.py": CHANGED}, "change")
    repo, _ = _base(tmp_path / "vendored")
    base = _commit(repo, {"vendor/hyper.py/README.txt": "a vendored project\n"}, "vendor")
    head = _commit(repo, {"src/pkg/mod.py": CHANGED}, "change")

    result = scorecard.score(repo, base, head, only=[dimension]).dimension(dimension)
    expected = scorecard.score(plain, plain_base, plain_head, only=[dimension])

    assert result is not None
    twin = expected.dimension(dimension)
    assert twin is not None
    # The directory holds no Python, so the score is the one without it.
    assert (result.score, result.gate) == (twin.score, twin.gate)


@pytest.mark.parametrize("dimension", DIMENSIONS)
def test_symlink_to_nothing(tmp_path: Path, dimension: str) -> None:
    repo, base = _base(tmp_path)
    head = _link(repo, "src/pkg/gone.py", "missing.py", "dangling link")

    result = scorecard.score(repo, base, head, only=[dimension]).dimension(dimension)

    assert result is not None


@pytest.mark.parametrize("dimension", DIMENSIONS)
def test_symlink_to_a_directory(tmp_path: Path, dimension: str) -> None:
    repo, base = _base(tmp_path)
    head = _link(repo, "src/alias.py", "pkg", "directory link")

    result = scorecard.score(repo, base, head, only=[dimension]).dimension(dimension)

    assert result is not None


def test_python_files_keeps_readable_files_only(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "b.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "a.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "vendored.py").mkdir()
    (tmp_path / "vendored.py" / "inner.py").write_text("z = 3\n", encoding="utf-8")
    os.symlink("pkg/b.py", tmp_path / "same.py")
    os.symlink("missing.py", tmp_path / "gone.py")
    os.symlink("pkg", tmp_path / "alias.py")

    found = [p.relative_to(tmp_path).as_posix() for p in pyast.python_files(tmp_path)]

    assert found == ["a.py", "pkg/b.py", "same.py", "vendored.py/inner.py"]
