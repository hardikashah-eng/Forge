from pathlib import Path

import pytest

from forge import scorecard
from tests.test_compliance import _commit, _repo

CODE = (
    'def area(w: int, h: int) -> int:\n    """Area."""\n    return w * h\n\n\n'
    "def perimeter(w: int, h: int) -> int:\n    return 2 * (w + h)\n"
)
TEST = "from pkg.geo import area\n\n\ndef test_area() -> None:\n    assert area(2, 3) == 6\n"
PYPROJECT = '[project]\nname = "x"\ndependencies = ["requests>=2"]\n'
PYPROJECT_MORE = '[project]\nname = "x"\ndependencies = ["requests>=2", "Rich", "numpy"]\n'


def _coverage_xml(path: Path, hits: dict[int, int]) -> Path:
    lines = "".join(f'<line number="{n}" hits="{h}"/>' for n, h in hits.items())
    path.write_text(
        '<?xml version="1.0"?><coverage><sources><source>src</source></sources><packages>'
        f'<package><classes><class filename="pkg/geo.py"><lines>{lines}</lines></class>'
        "</classes></package></packages></coverage>",
        encoding="utf-8",
    )
    return path


def test_signals_with_coverage_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "pyproject.toml": PYPROJECT}, "base")
    head = _commit(
        repo,
        {"src/pkg/geo.py": CODE, "tests/test_geo.py": TEST, "pyproject.toml": PYPROJECT_MORE},
        "head",
    )
    report = _coverage_xml(tmp_path / "coverage.xml", {1: 1, 3: 1, 6: 1, 7: 0})
    monkeypatch.setenv("FORGE_COVERAGE", str(report))

    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["coverage"] == 0.75
    assert by_id["tests"] == pytest.approx(5 / 7)
    assert by_id["docs"] == 0.5
    assert by_id["dependencies"] == 2
    assert "coverage_report_sha256" in d.extra


def test_without_coverage_the_signal_is_not_measured(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/geo.py": CODE, "tests/test_geo.py": TEST}, "head")

    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")

    assert d is not None
    coverage = next(s for s in d.signals if s.id == "coverage")
    assert coverage.raw is None
    assert d.incomplete
    assert d.score is not None
