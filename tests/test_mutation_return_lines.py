"""Mutation testing: a ``return-none`` mutant on ``return (`` with the value on the lines
below belongs to the ``return`` line. It starts, is counted against ``per_line`` and is
reported there, and it no longer takes the slot of the value's first line."""

import json
import shlex
import sys
from pathlib import Path

from forge import mutation
from tests.test_compliance import _commit, _repo
from tests.test_mutation import LIB, LIB_TEST, _mutate

WRAPPED = (
    "def between(x: int, lo: int, hi: int) -> bool:\n"  # 1
    "    return (\n"  # 2
    "        lo < x\n"  # 3
    "        and x < hi\n"  # 4
    "    )\n"  # 5
)


def _rows(mutants: list[mutation.Mutant]) -> list[tuple[int, str, str]]:
    return [(m.line, m.operator, m.replacement) for m in mutants]


def test_each_changed_line_of_a_wrapped_return_keeps_its_own_mutant() -> None:
    got = mutation.mutants_for("w.py", WRAPPED, {2, 3, 4}, per_line=1)
    assert _rows(got) == [
        (2, "return-none", "return None"),
        (3, "boundary", "(lo <= x)"),
        (4, "boundary", "(x <= hi)"),
    ]
    assert got[0].original == "return ( lo < x and x < hi )"


def test_only_the_return_line_changed_reports_that_line() -> None:
    got = mutation.mutants_for("w.py", WRAPPED, {2}, per_line=1)
    assert [(m.line, m.end_line, m.operator) for m in got] == [(2, 5, "return-none")]


def test_the_wrapped_return_none_mutant_returns_none() -> None:
    (mutant,) = mutation.mutants_for("w.py", WRAPPED, {2}, per_line=1)
    scope: dict[str, object] = {}
    exec(compile(mutation.apply(WRAPPED, mutant), "w.py", "exec"), scope)  # noqa: S102
    between = scope["between"]
    assert callable(between)
    assert between(5, 0, 10) is None


def test_per_line_counts_the_line_a_mutant_belongs_to() -> None:
    source = "def g(n: int) -> int:\n    m = 0; return (\n        n + 1\n    )\n"
    one = mutation.mutants_for("g.py", source, {2, 3}, per_line=1)
    assert _rows(one) == [(2, "return-none", "return None"), (3, "arithmetic", "(n - 1)")]
    two = mutation.mutants_for("g.py", source, {2, 3}, per_line=2)
    assert _rows(two) == [
        (2, "constant", "(1)"),
        (2, "return-none", "return None"),
        (3, "arithmetic", "(n - 1)"),
        (3, "constant", "(0)"),
    ]


def test_a_return_whose_value_starts_on_its_line_is_unchanged() -> None:
    source = "def f(a: int) -> int:\n    return max(\n        a, 1)\n"
    (mutant,) = mutation.mutants_for("f.py", source, {2}, per_line=1)
    assert (mutant.line, mutant.col, mutant.end_line) == (2, 11, 3)
    assert (mutant.operator, mutant.replacement) == ("return-none", "None")


def test_the_value_line_mutant_runs_and_its_survivor_is_reported(tmp_path: Path) -> None:
    head_lib = LIB + "\n\n" + WRAPPED  # `return (` is line 6, `lo < x` line 7
    weak = (  # no edge values: both boundary mutants survive
        "from lib import between\n\n\ndef test_between_middle() -> None:\n"
        "    assert between(5, 0, 10) is True\n    assert between(20, 0, 10) is False\n"
    )
    # The outer trusted test run already installed pytest, but has no network.
    # Configure the *toy repo's base* to reuse that interpreter instead of
    # creating a nested venv that would have to download pytest again.
    command = (
        f"{shlex.quote(sys.executable)} -m pytest -p no:cacheprovider -o addopts= -q "
        "--junitxml={report}/junit.xml"
    )
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "lib.py": LIB,
            "tests/test_lib.py": LIB_TEST,
            ".forge/standards/python.yaml": json.dumps({"tests": {"setup": [], "run": command}}),
        },
        "base",
    )
    head = _commit(repo, {"lib.py": head_lib, "tests/test_between.py": weak}, "head")
    evidence = _mutate(repo, base, head)
    assert evidence.status == "measured", evidence.reason
    assert [(m.line, m.operator, m.outcome) for m in evidence.mutants] == [
        (6, "return-none", "killed"),
        (7, "boundary", "survived"),
        (8, "boundary", "survived"),
    ]
    assert evidence.lines == 3
    assert "`lib.py:7`" in mutation.markdown(evidence)
