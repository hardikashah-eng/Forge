"""Mutation testing on Python files that start with a UTF-8 byte-order mark.

Python reads a leading BOM as an encoding mark and imports such a file normally, but
``ast.parse`` on text rejects it, so these files used to get no mutants at all.
"""

from pathlib import Path

from forge import mutation
from forge.context import open_context
from tests.test_compliance import _commit, _repo
from tests.test_mutation import GRADE, LIB, LIB_TEST, STRONG

BOM = "\ufeff"
ONE_LINER = "def big(n: int) -> bool: return n >= 10\n"
ONE_LINER_TEST = (
    "from lib import big\n\n\ndef test_big() -> None:\n    assert big(10)\n    assert not big(9)\n"
)


def test_a_bom_file_gets_the_same_mutants_as_without_it() -> None:
    lines = set(range(1, 10))
    plain = mutation.mutants_for("lib.py", GRADE, lines)
    assert plain
    assert mutation.mutants_for("lib.py", BOM + GRADE, lines) == plain


def test_a_line_one_mutant_replaces_the_right_bytes_after_the_bom() -> None:
    (mutant,) = mutation.mutants_for("lib.py", BOM + ONE_LINER, {1})
    assert (mutant.operator, mutant.original) == ("boundary", "n >= 10")
    mutated = mutation.apply(BOM + ONE_LINER, mutant)
    assert mutated == BOM + "def big(n: int) -> bool: return (n > 10)\n"


def test_a_later_line_mutant_keeps_the_bom() -> None:
    mutants = mutation.mutants_for("lib.py", BOM + GRADE, {6})
    assert [(m.line, m.original) for m in mutants] == [(6, "score >= 90")]
    mutated = mutation.apply(BOM + GRADE, mutants[0])
    assert mutated == BOM + GRADE.replace("score >= 90", "(score > 90)")


def test_function_body_lines_ignore_the_bom() -> None:
    assert mutation.function_body_lines(BOM + GRADE) == mutation.function_body_lines(GRADE)
    assert mutation.function_body_lines(BOM + GRADE) == {2, 6, 7, 8, 9, 10}


def _mutate(tmp_path: Path, head_files: dict[str, str | None]) -> mutation.MutationEvidence:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": LIB_TEST}, "base")
    head = _commit(repo, head_files, "head")
    with open_context(repo, base, head) as ctx:
        return mutation.collect(ctx, timeout=300, mutant_timeout=60)


def test_a_bom_file_is_measured_like_any_other(tmp_path: Path) -> None:
    evidence = _mutate(tmp_path, {"lib.py": BOM + GRADE, "tests/test_grade.py": STRONG})
    assert evidence.status == "measured", evidence.reason
    assert [m.outcome for m in evidence.mutants] == ["killed"] * 5
    assert evidence.files == ["lib.py"]


def test_a_line_one_mutant_in_a_bom_file_is_run_and_caught(tmp_path: Path) -> None:
    lib = BOM + ONE_LINER + "\n\n" + LIB  # keeps add() for the target branch's test
    evidence = _mutate(tmp_path, {"lib.py": lib, "tests/test_big.py": ONE_LINER_TEST})
    assert evidence.status == "measured", evidence.reason
    first = [m for m in evidence.mutants if m.line == 1]
    assert [(m.original, m.outcome, m.killed_by) for m in first] == [
        ("n >= 10", "killed", ["test_big"])
    ]


def test_a_mutant_found_without_the_bom_lands_on_the_same_code_with_it() -> None:
    (mutant,) = mutation.mutants_for("lib.py", ONE_LINER, {1})
    assert mutation.apply(BOM + ONE_LINER, mutant) == BOM + mutation.apply(ONE_LINER, mutant)
