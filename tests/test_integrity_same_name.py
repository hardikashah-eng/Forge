"""Test integrity: a same-named test in another file is a different test, not a move.

Python tests are named by function (and class), so two files often share a name such as
``test_parse``. A removed test is matched to another file only when a test of that name
*arrived* there; one that was already there can't stand in for it.
"""

from pathlib import Path

from forge import compliance
from forge.integrity import check_tests
from tests.test_compliance import _commit, _repo

PARSE_TWO = """def test_parse() -> None:
    assert int("1") == 1
    assert int("2") == 2


def test_other() -> None:
    assert len("x") == 1
"""

OTHER_ONLY = """def test_other() -> None:
    assert len("x") == 1
"""

LOAD_THREE = """def test_parse() -> None:
    assert str(1) == "1"
    assert str(2) == "2"
    assert str(3) == "3"
"""

LOAD_ONE = """def test_parse() -> None:
    assert str(1) == "1"
"""

EXTRA = """

def test_more() -> None:
    assert str(4) == "4"
"""


def _trees(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> tuple[Path, Path]:
    roots = (tmp_path / "base", tmp_path / "head")
    for root, files in zip(roots, (base, head), strict=True):
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
    return roots


def _codes(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> list[tuple[str, str]]:
    base_root, head_root = _trees(tmp_path, base, head)
    changed = sorted(set(base) | set(head))
    deleted = sorted(set(base) - set(head))
    found = check_tests(base_root, head_root, changed, deleted)
    return sorted((f.code, f.path) for f in found)


def test_removal_is_not_hidden_by_a_same_named_test_already_in_another_file(
    tmp_path: Path,
) -> None:
    codes = _codes(
        tmp_path,
        {"tests/test_a.py": PARSE_TWO, "tests/test_b.py": LOAD_THREE},
        {"tests/test_a.py": OTHER_ONLY, "tests/test_b.py": LOAD_THREE + EXTRA},
    )

    assert codes == [("test-removed", "tests/test_a.py")]


def test_removal_is_not_reported_as_weakening_another_files_test(tmp_path: Path) -> None:
    codes = _codes(
        tmp_path,
        {"tests/test_a.py": PARSE_TWO, "tests/test_b.py": LOAD_ONE},
        {"tests/test_a.py": OTHER_ONLY, "tests/test_b.py": LOAD_ONE + EXTRA},
    )

    assert codes == [("test-removed", "tests/test_a.py")]


def test_new_empty_test_named_like_a_test_elsewhere_is_caught(tmp_path: Path) -> None:
    codes = _codes(
        tmp_path,
        {"tests/test_a.py": PARSE_TWO},
        {"tests/test_a.py": PARSE_TWO + EXTRA, "tests/test_c.py": "def test_other():\n    pass\n"},
    )

    assert codes == [("test-without-assertions", "tests/test_c.py")]


def test_a_real_move_still_is_not_a_removal(tmp_path: Path) -> None:
    codes = _codes(
        tmp_path,
        {"tests/test_a.py": PARSE_TWO, "tests/test_b.py": LOAD_ONE},
        {"tests/test_a.py": OTHER_ONLY, "tests/test_b.py": OTHER_ONLY.replace("other", "b")},
    )

    # test_a's test_parse has nowhere to have moved to; test_b's test_parse is gone too
    assert codes == [("test-removed", "tests/test_a.py"), ("test-removed", "tests/test_b.py")]

    moved = _codes(
        tmp_path / "moved",
        {"tests/test_a.py": PARSE_TWO},
        {"tests/test_a.py": OTHER_ONLY, "tests/test_new.py": PARSE_TWO.split("\n\n\n")[0] + "\n"},
    )

    assert moved == []


def test_one_arrival_stands_in_for_one_removed_test(tmp_path: Path) -> None:
    codes = _codes(
        tmp_path,
        {"tests/test_a.py": PARSE_TWO, "tests/test_b.py": LOAD_ONE},
        {
            "tests/test_a.py": OTHER_ONLY,
            "tests/test_b.py": OTHER_ONLY.replace("other", "b"),
            "tests/test_new.py": LOAD_ONE,
        },
    )

    # the earliest removed test (test_a's) takes the arrival; test_b's is still removed
    assert codes == [
        ("assertions-reduced", "tests/test_new.py"),
        ("test-removed", "tests/test_b.py"),
    ]


def test_compliance_gate_sees_the_removal(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"tests/test_a.py": PARSE_TWO, "tests/test_b.py": LOAD_THREE}, "base")
    head = _commit(
        repo, {"tests/test_a.py": OTHER_ONLY, "tests/test_b.py": LOAD_THREE + EXTRA}, "head"
    )

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    integrity = [s.finding for s in python.new if s.finding.kind == "integrity"]
    assert [(f.code, f.path) for f in integrity] == [("test-removed", "tests/test_a.py")]
    assert verdict.gate != "pass"
    assert any("test(s) removed, skipped or weakened" in r for r in verdict.reasons)
