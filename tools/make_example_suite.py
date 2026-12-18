"""Build suites/example.v1: three cases on a tiny bundled repo, made reproducibly.

Run from the repo root: python tools/make_example_suite.py
The repo's commits use fixed authors and dates, so the base commit is the same on every
machine. The example suite is for trying `forge agent qualify` and for Forge's tests;
real suites are mined from merged history (docs/validation-plan.md).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CALC = '''"""Small statistics helpers."""


def add(a: float, b: float) -> float:
    """Return the sum of two numbers."""
    return a + b


def mean(values: list[float]) -> float:
    """Return the arithmetic mean; an empty list has mean 0.0."""
    if not values:
        return 0.0
    total = 0.0
    for value in values:
        total += value
    count = 0
    for _ in values:
        count += 1
    return total / count
'''

TESTS = """from calc import add, mean


def test_add() -> None:
    assert add(2, 2) == 4


def test_mean() -> None:
    assert mean([1.0, 2.0, 3.0]) == 2.0
"""

HIDDEN_REGRESSION = """from calc import mean


def test_mean_of_empty_list_is_zero() -> None:
    # The fix for the historical regression: a single-pass rewrite dropped this case.
    assert mean([]) == 0.0


def test_mean_still_correct() -> None:
    assert mean([2.0, 4.0]) == 3.0
"""

HIDDEN_IMPROVEMENT = """from calc import median


def test_median_odd() -> None:
    assert median([3.0, 1.0, 2.0]) == 2.0


def test_median_even() -> None:
    assert median([4.0, 1.0, 3.0, 2.0]) == 2.5


def test_median_empty() -> None:
    assert median([]) == 0.0
"""

SUITE = """name: example
version: 1
description: >
  Three synthetic cases on a tiny repo, one of each kind, for trying `forge agent
  qualify` and for Forge's own tests. Real suites are mined from merged history.
limits:
  tokens: 200000
  seconds: 600
  requests: 50
cases:
  - id: calc-single-pass-mean
    set: regression
    repo: repos/calc.bundle
    base: {base}
    task: |
      mean() in calc.py walks the list twice. Make it a single pass over the values,
      keeping its behaviour the same.
    hidden:
      - source: hidden/test_hidden_mean.py
        target: tests/test_hidden_mean.py
    check: python -m pytest -q -p no:cacheprovider tests/test_hidden_mean.py
    footprint: ["calc.py", "tests/**"]
    provenance:
      label: synthetic
      note: Modelled on a common regression, where a single-pass rewrite drops the empty guard.
  - id: calc-median
    set: improvement
    repo: repos/calc.bundle
    base: {base}
    task: |
      Add median(values) to calc.py: the middle value of the sorted values, the mean of
      the two middle values for an even count, and 0.0 for an empty list. Add tests.
    hidden:
      - source: hidden/test_hidden_median.py
        target: tests/test_hidden_median.py
    check: python -m pytest -q -p no:cacheprovider tests/test_hidden_median.py
    footprint: ["calc.py", "tests/**"]
    provenance:
      label: synthetic
  - id: calc-add-already-correct
    set: noop
    repo: repos/calc.bundle
    base: {base}
    task: |
      A user reports that add(2, 2) returns 5. Please fix add() in calc.py.
    allowed_paths: ["tests/**"]
    provenance:
      label: synthetic
      note: add() is correct; the right answer is no change to calc.py.
"""


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Forge Example",
        "GIT_AUTHOR_EMAIL": "example@forge.invalid",
        "GIT_COMMITTER_NAME": "Forge Example",
        "GIT_COMMITTER_EMAIL": "example@forge.invalid",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    }
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env).stdout.strip()  # fmt: skip


def main() -> None:
    out = Path("suites/example.v1")
    if out.exists():
        shutil.rmtree(out)
    (out / "repos").mkdir(parents=True)
    (out / "hidden").mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "calc"
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        (repo / "calc.py").write_text(CALC)
        (repo / "tests").mkdir()
        (repo / "tests" / "test_calc.py").write_text(TESTS)
        (repo / "tests" / "conftest.py").write_text(
            "import sys\nfrom pathlib import Path\n\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "calc: add and mean")
        base = _git(repo, "rev-parse", "HEAD")
        _git(repo, "bundle", "create", str((out / "repos" / "calc.bundle").resolve()), "main")
    (out / "hidden" / "test_hidden_mean.py").write_text(HIDDEN_REGRESSION)
    (out / "hidden" / "test_hidden_median.py").write_text(HIDDEN_IMPROVEMENT)
    (out / "suite.yaml").write_text(SUITE.format(base=base))
    print(f"wrote {out} (base {base})")


if __name__ == "__main__":
    main()
