from pathlib import Path

from forge import scorecard
from tests.test_compliance import _commit, _repo

ORIGINAL = '''def summarize(rows: list[dict[str, int]]) -> dict[str, int]:
    """Total each column."""
    totals: dict[str, int] = {}
    for row in rows:
        for key, value in row.items():
            if value > 0:
                totals[key] = totals.get(key, 0) + value
            else:
                totals[key] = totals.get(key, 0)
    return totals
'''

COPY = """def tally(items: list[dict[str, int]]) -> dict[str, int]:
    acc: dict[str, int] = {}
    for item in items:
        for name, amount in item.items():
            if amount > 1:
                acc[name] = acc.get(name, 0) + amount
            else:
                acc[name] = acc.get(name, 0)
    return acc
"""


def test_reimplementing_existing_code_is_caught(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/stats.py": ORIGINAL}, "base")
    head = _commit(repo, {"src/pkg/report.py": COPY}, "head")

    d = scorecard.score(repo, base, head, only=["reusability"]).dimension("reusability")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["reimplemented"] == 1
    assert by_id["shared_api"] == 0  # tally has no docstring and no test
    # clones 0 → 45 points; 1 re-implementation → 17.5 of 35; undocumented API → 0 of 20
    assert d.score == 63
    assert any("re-implements src/pkg/stats.py::summarize" in i.message for i in d.items)


def test_copy_paste_is_a_clone(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/stats.py": ORIGINAL}, "base")
    copied = ORIGINAL.replace("def summarize", "def summarize_again").replace("0)", "9)")
    head = _commit(repo, {"src/pkg/other.py": copied}, "head")

    d = scorecard.score(repo, base, head, only=["reusability"]).dimension("reusability")

    assert d is not None
    clones = next(s for s in d.signals if s.id == "clones")
    assert clones.raw is not None and clones.raw > 0.5


def test_documented_tested_new_api_scores_100(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(
        repo,
        {
            "src/pkg/area.py": 'def area(w: int, h: int) -> int:\n    """Area."""\n'
            "    return w * h\n",
            "tests/test_area.py": "from pkg.area import area\n\n\ndef test_area() -> None:\n"
            "    assert area(2, 3) == 6\n",
        },
        "head",
    )

    d = scorecard.score(repo, base, head, only=["reusability"]).dimension("reusability")

    assert d is not None
    assert d.score == 100
