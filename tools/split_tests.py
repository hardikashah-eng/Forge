"""Split the test suite into N smaller suites that run in parallel (CI's test matrix).

    python tools/split_tests.py 3/10     # the test files of suite 3 of 10, one per line

Every ``tests/test_*.py`` file goes to exactly one suite. Files are weighed by their size in
bytes (a stand-in for how long they take) and dealt out largest first, each to the lightest
suite so far, ties to the lowest-numbered suite. The split depends only on the files, so
every job of the matrix computes the same one, and a new test file lands in a suite without
anyone editing a list.
"""

from __future__ import annotations

import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent / "tests"


def find_tests(root: Path = TESTS) -> list[Path]:
    """Every test file under ``root``, in path order."""
    return sorted(p for p in root.rglob("test_*.py") if "__pycache__" not in p.parts)


def split(files: list[Path], count: int) -> list[list[Path]]:
    """``files`` dealt into ``count`` suites of roughly equal total size, each in path order."""
    if count < 1:
        raise ValueError(f"the number of suites must be at least 1, got {count}")
    suites: list[list[Path]] = [[] for _ in range(count)]
    weights = [0] * count
    for path in sorted(files, key=lambda p: (-p.stat().st_size, p.as_posix())):
        lightest = min(range(count), key=lambda i: (weights[i], i))
        suites[lightest].append(path)
        weights[lightest] += path.stat().st_size
    return [sorted(suite) for suite in suites]


def parse(spec: str) -> tuple[int, int]:
    """``"3/10"`` -> (3, 10); suites are numbered from 1."""
    index, _, count = spec.partition("/")
    try:
        i, n = int(index), int(count)
    except ValueError:
        raise ValueError(f"expected INDEX/COUNT such as 3/10, got {spec!r}") from None
    if not 1 <= i <= n:
        raise ValueError(f"suite {i} doesn't exist in {n} suites")
    return i, n


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python tools/split_tests.py INDEX/COUNT", file=sys.stderr)
        return 2
    try:
        index, count = parse(argv[0])
    except ValueError as exc:
        print(f"split_tests: {exc}", file=sys.stderr)
        return 2
    root = TESTS.parent
    for path in split(find_tests(), count)[index - 1]:
        print(path.relative_to(root).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
