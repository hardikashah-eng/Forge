"""Penalty-scored custom dimensions charge violations, and each signal shows what it cost.

A ``file_present`` or ``requirement_ids`` signal is good when its value is 1, so in a
penalty dimension it costs points when the required file is missing or a unit is
untraced, never when the PR did the right thing. A count signal (``diff_stats``) costs
points per line or file, and the signal's ``points`` says so instead of 0.
"""

from pathlib import Path

from forge import scorecard
from forge.dimensions import DimensionResult
from tests.test_compliance import _commit, _repo

EVIDENCE = """\
id: evidence
title: Safety evidence
status: active
applies_to:
  paths: ["src/**"]
scoring:
  method: penalty
  signals:
    - id: safety_doc
      collector: file_present
      params: { require_changed: ["docs/safety/**"], points: 40 }
    - id: trace
      collector: requirement_ids
      params: { pattern: "REQ-[0-9]+", source: [code_comments], points: 25 }
gates:
  review_below: 100
"""

SIZE = """\
id: size
title: Change size
status: active
scoring:
  method: penalty
  signals:
    - id: files
      collector: diff_stats
      params: { metric: files, points: 3 }
"""


def _base(tmp_path: Path) -> tuple[Path, str]:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {
        ".forge/dimensions/evidence.yaml": EVIDENCE,
        ".forge/dimensions/size.yaml": SIZE,
        "src/a.py": "a = 1\n",
        "src/b.py": "b = 1\n",
        "docs/safety/analysis.md": "v1\n",
    }
    return repo, _commit(repo, files, "base")


def _points(d: DimensionResult) -> dict[str, float]:
    return {s.id: s.points for s in d.signals}


def test_doing_the_right_thing_costs_nothing(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {"src/a.py": "a = 2  # REQ-7\n", "docs/safety/analysis.md": "v2\n"},
                   "traced change with its safety analysis")  # fmt: skip
    d = scorecard.score(repo, base, head).dimension("evidence")
    assert d is not None
    assert d.score == 100 and d.gate == "pass"  # on main: 35, charged for both
    assert _points(d) == {"safety_doc": 0.0, "trace": 0.0}
    assert d.items == []


def test_missing_evidence_costs_points_and_names_the_gap(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {"src/a.py": "a = 2\n", "src/b.py": "b = 2  # REQ-9\n"},
                   "one untraced file, no safety analysis")  # fmt: skip
    d = scorecard.score(repo, base, head).dimension("evidence")
    assert d is not None
    assert d.score == 100 - 40 - 25 and d.gate == "review"  # on main: 87.5 → 88
    assert _points(d) == {"safety_doc": -40.0, "trace": -25.0}
    assert sorted((i.signal, i.path) for i in d.items) == [
        ("file_present", "src/a.py"),
        ("requirement_ids", "src/a.py"),
    ]


def test_count_signals_show_the_points_they_cost(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {"src/a.py": "a = 3\n", "src/b.py": "b = 3\n"}, "two files")
    d = scorecard.score(repo, base, head).dimension("size")
    assert d is not None
    assert d.score == 94
    assert _points(d) == {"files": -6.0}  # on main the signal said 0 while costing 6


def test_weighted_dimensions_are_unchanged(tmp_path: Path) -> None:
    weighted = (
        EVIDENCE.replace("method: penalty", "method: weighted")
        .replace("points: 40 }", "points: 40 }\n      good: 1\n      bad: 0\n      weight: 0.5")
        .replace("points: 25 }", "points: 25 }\n      good: 1\n      bad: 0\n      weight: 0.5")
    )
    repo = _repo(tmp_path)
    base = _commit(repo, {".forge/dimensions/evidence.yaml": weighted, "src/a.py": "a = 1\n",
                          "src/b.py": "b = 1\n"}, "base")  # fmt: skip
    head = _commit(repo, {"src/a.py": "a = 2  # REQ-1\n", "src/b.py": "b = 2\n"}, "half traced")
    d = scorecard.score(repo, base, head).dimension("evidence")
    assert d is not None
    assert d.score == 25  # trace 0.5 x 0.5, no safety doc
    assert d.items == []  # findings only appear on penalty dimensions
