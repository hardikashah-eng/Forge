"""Changed-line coverage with a Cobertura report that lists several ``<source>`` roots.

``pytest --cov=pkg_a --cov=pkg_b`` names ``pkg_a/utils.py`` and ``pkg_b/utils.py`` both
``utils.py``, and a ``<class>`` doesn't say which source it belongs to. Forge places each
name against the head tree: a name that exists under one source is that file, and a name
that exists under several isn't used, because its hits could be either file's.
"""

from pathlib import Path

import pytest

from forge import scorecard
from forge.dimensions import DimensionResult
from forge.dimensions.maintainability import _coverage
from tests.test_compliance import _commit, _repo

ROOT = "/ci/work/repo"
CODE = 'def grow(x: int) -> int:\n    """Grow x."""\n    y = x * 2\n    return y\n'
OTHER = "def other() -> int:\n    return 1\n"


def _class(filename: str, hits: int, lines: int = 4) -> str:
    body = "".join(f'<line number="{n}" hits="{hits}"/>' for n in range(1, lines + 1))
    return f'<class filename="{filename}"><lines>{body}</lines></class>'


def _report(path: Path, sources: list[str], *classes: str) -> Path:
    roots = "".join(f"<source>{s}</source>" for s in sources)
    path.write_text(
        f'<?xml version="1.0"?><coverage><sources>{roots}</sources><packages>'
        f'<package name="."><classes>{"".join(classes)}</classes></package>'
        "</packages></coverage>",
        encoding="utf-8",
    )
    return path


def _score(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    base_files: dict[str, str | None],
    head_files: dict[str, str | None],
    report: Path,
) -> DimensionResult:
    repo = _repo(tmp_path)
    base = _commit(repo, base_files, "base")
    head = _commit(repo, head_files, "head")
    monkeypatch.setenv("FORGE_COVERAGE", str(report))
    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")
    assert d is not None
    return d


def _coverage_raw(d: DimensionResult) -> float | None:
    return next(s.raw for s in d.signals if s.id == "coverage")


TWO = [f"{ROOT}/pkg_a", f"{ROOT}/pkg_b"]
BOTH: dict[str, str | None] = {
    "pkg_a/__init__.py": "",
    "pkg_b/__init__.py": "",
    "pkg_b/utils.py": OTHER,
}


def test_a_name_under_two_sources_does_not_lend_the_other_files_hits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # coverage.py keeps one <class> per relative name; here pkg_b's survived, fully run.
    report = _report(tmp_path / "coverage.xml", TWO, _class("utils.py", 1))
    d = _score(tmp_path, monkeypatch, BOTH, {"pkg_a/utils.py": CODE}, report)

    # main read pkg_b's hits for pkg_a/utils.py: coverage 1.0, score 75, gate pass.
    assert _coverage_raw(d) is None
    assert d.score == 58
    assert d.extra.get("undemoted_gate", d.gate) == "review"  # informational by default


def test_a_merged_report_does_not_flag_lines_from_the_other_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both files listed; pkg_a's lines ran, pkg_b's (listed last) never did.
    report = _report(tmp_path / "coverage.xml", TWO, _class("utils.py", 1), _class("utils.py", 0))
    d = _score(tmp_path, monkeypatch, BOTH, {"pkg_a/utils.py": CODE}, report)

    # main: coverage 0.0 and four "changed line never executed" items from pkg_b's lines.
    assert _coverage_raw(d) is None
    assert not [i for i in d.items if i.signal == "coverage"]


def test_a_file_outside_every_source_does_not_borrow_a_namesake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base: dict[str, str | None] = {
        "pkg_a/__init__.py": "",
        "pkg_b/__init__.py": "",
        "pkg_a/utils.py": OTHER,
    }
    report = _report(tmp_path / "coverage.xml", TWO, _class("utils.py", 1))
    d = _score(tmp_path, monkeypatch, base, {"tools/utils.py": CODE}, report)

    # main matched tools/utils.py to the bare "utils.py" entry (pkg_a's file).
    assert _coverage_raw(d) is None


def test_a_name_under_one_source_still_reads_its_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base: dict[str, str | None] = {"pkg_a/__init__.py": "", "pkg_b/__init__.py": ""}
    report = _report(tmp_path / "coverage.xml", TWO, _class("utils.py", 0))
    d = _score(tmp_path, monkeypatch, base, {"pkg_a/utils.py": CODE}, report)

    assert _coverage_raw(d) == 0.0
    assert len([i for i in d.items if i.signal == "coverage"]) == 4


def test_one_source_is_read_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = _report(tmp_path / "coverage.xml", [f"{ROOT}/pkg_a"], _class("utils.py", 1))
    d = _score(tmp_path, monkeypatch, BOTH, {"pkg_a/utils.py": CODE}, report)

    assert _coverage_raw(d) == 1.0


def test_coverage_places_names_against_the_tree(tmp_path: Path) -> None:
    for path in ["pkg_a/one.py", "pkg_a/both.py", "pkg_b/both.py"]:
        (tmp_path / "tree" / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "tree" / path).write_text("x = 1\n", encoding="utf-8")
    report = _report(
        tmp_path / "coverage.xml",
        TWO,
        _class("one.py", 1, 1),
        _class("both.py", 1, 1),
        _class("gone.py", 1, 1),
    )

    lines = _coverage(report, tmp_path / "tree")

    assert lines["pkg_a/one.py"] == {1: 1}
    assert not [k for k in lines if k.endswith("both.py")]
    # A name Forge can't place keeps the keys it always had.
    assert lines["gone.py"] == {1: 1}
    assert lines[f"{ROOT}/pkg_b/gone.py"] == {1: 1}
    assert "one.py" not in lines
    # Without a tree, nothing changes.
    assert "both.py" in _coverage(report)


def test_sources_outside_the_tree_keep_the_old_keys(tmp_path: Path) -> None:
    (tmp_path / "tree").mkdir()
    report = _report(tmp_path / "coverage.xml", TWO, _class("utils.py", 1, 1))

    lines = _coverage(report, tmp_path / "tree")

    assert set(lines) == {"utils.py", f"{ROOT}/pkg_a/utils.py", f"{ROOT}/pkg_b/utils.py"}


def test_sources_that_exist_on_disk_are_placed_by_the_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # In CI the sources are the real checkout, so they exist on disk; Forge still
    # places them against the head tree, never by looking outside it.
    checkout = tmp_path / "checkout"
    for name in ["pkg_a", "pkg_b"]:
        (checkout / name).mkdir(parents=True)
    sources = [str(checkout / "pkg_a"), str(checkout / "pkg_b")]
    report = _report(tmp_path / "coverage.xml", sources, _class("utils.py", 1))
    d = _score(tmp_path, monkeypatch, BOTH, {"pkg_a/utils.py": CODE}, report)

    assert _coverage_raw(d) is None
