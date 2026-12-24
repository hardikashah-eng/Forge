"""Changed-line coverage reads each changed file's own entry in the Cobertura report.

A report rooted at the package (``pytest --cov=pkg``) names files relative to it, so
``src/pkg/geo.py`` is ``geo.py`` and ``src/pkg/sub/geo.py`` is ``sub/geo.py``. Both are
suffixes of the second path; the longer one is the file's own entry.
"""

from pathlib import Path

import pytest

from forge import scorecard
from forge.dimensions.maintainability import _hits_for
from tests.test_compliance import _commit, _repo

TOP = "def top(x: int) -> int:\n    return x + 1\n"
SUB = 'def sub(x: int) -> int:\n    """Twice x."""\n    y = x * 2\n    return y\n'


def _class(filename: str, hits: int, lines: int) -> str:
    body = "".join(f'<line number="{n}" hits="{hits}"/>' for n in range(1, lines + 1))
    return f'<class filename="{filename}"><lines>{body}</lines></class>'


def _report(path: Path, top: str, sub: str) -> Path:
    """coverage.py's layout: one package per directory, the root package (".") first."""
    path.write_text(
        '<?xml version="1.0"?><coverage><sources><source>/ci/work/repo/src/pkg</source>'
        f'</sources><packages><package name="."><classes>{top}</classes></package>'
        f'<package name="sub"><classes>{sub}</classes></package></packages></coverage>',
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize("name", ["geo.py", "__init__.py"])
def test_a_nested_file_reads_its_own_entry_not_a_shorter_namesake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {f"src/pkg/{name}": TOP, "src/pkg/sub/__init__.py": ""}, "base")
    head = _commit(repo, {f"src/pkg/sub/{name}": SUB}, "head")
    # The top-level namesake never ran; every line of the changed nested file did.
    report = _report(tmp_path / "coverage.xml", _class(name, 0, 4), _class(f"sub/{name}", 1, 4))
    monkeypatch.setenv("FORGE_COVERAGE", str(report))

    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")

    assert d is not None
    coverage = next(s for s in d.signals if s.id == "coverage")
    assert coverage.raw == 1.0
    assert not [i for i in d.items if i.signal == "coverage"]


def test_the_top_level_file_still_reads_its_own_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/sub/geo.py": SUB}, "base")
    head = _commit(repo, {"src/pkg/geo.py": TOP}, "head")
    report = _report(tmp_path / "coverage.xml", _class("geo.py", 0, 2), _class("sub/geo.py", 1, 4))
    monkeypatch.setenv("FORGE_COVERAGE", str(report))

    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")

    assert d is not None
    assert next(s for s in d.signals if s.id == "coverage").raw == 0.0


def test_the_longest_shared_suffix_wins_in_any_report_order() -> None:
    top, nested = {1: 0}, {1: 1}
    for lines in ({"geo.py": top, "sub/geo.py": nested}, {"sub/geo.py": nested, "geo.py": top}):
        assert _hits_for(lines, "src/pkg/sub/geo.py") is nested
        assert _hits_for(lines, "src/pkg/geo.py") is top


def test_an_exact_entry_beats_an_absolute_one_and_no_match_is_none() -> None:
    exact, absolute = {1: 1}, {1: 0}
    lines = {"/ci/work/repo/src/pkg/geo.py": absolute, "src/pkg/geo.py": exact}
    assert _hits_for(lines, "src/pkg/geo.py") is exact
    assert _hits_for({"/ci/work/repo/src/pkg/geo.py": absolute}, "src/pkg/geo.py") is absolute
    assert _hits_for(lines, "src/other/geo.py") is None
    assert _hits_for({"eo.py": exact}, "src/pkg/geo.py") is None
