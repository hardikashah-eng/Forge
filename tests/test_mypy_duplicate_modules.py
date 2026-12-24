"""mypy refuses one run with two files of the same module name; Forge splits the run.

Files such as ``tools/a/main.py`` and ``tools/b/main.py``, or two ``conftest.py`` in
test directories without ``__init__.py``, are both the module ``main`` (``conftest``) to
mypy. Passed together, mypy stops with "Duplicate module named" (exit 2), so the
typecheck counted as a check that could not run, which the default policy blocks on.
"""

import importlib.util
from pathlib import Path

import pytest

from forge import compliance, standards
from forge.policy import Policy
from forge.runners.python import PythonRunner

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("mypy") is None, reason="mypy isn't importable"
)

BAD = 'value: int = "text"\n'
GOOD = "value: int = 1\n"


def _typecheck_only() -> standards.Standards:
    std = standards.load("python").standards
    std.checks = {"typecheck": std.checks["typecheck"]}
    return std


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _type_errors(tree: Path, files: list[str], work: Path) -> tuple[list[str], dict[str, str]]:
    result = PythonRunner().run(tree, files, _typecheck_only(), work)
    paths = sorted(f.path for f in result.findings if f.kind == "type")
    return paths, result.checks_failed_to_run


def test_two_files_with_the_same_module_name_are_both_typechecked(tmp_path: Path) -> None:
    tree = _tree(tmp_path / "tree", {"tools/a/main.py": BAD, "tools/b/main.py": BAD})

    paths, failed = _type_errors(tree, ["tools/a/main.py", "tools/b/main.py"], tmp_path / "w")

    assert failed == {}
    assert paths == ["tools/a/main.py", "tools/b/main.py"]


def test_three_conftest_files_without_packages_are_all_typechecked(tmp_path: Path) -> None:
    files = ["conftest.py", "tests/unit/conftest.py", "tests/integration/conftest.py"]
    tree = _tree(tmp_path / "tree", dict.fromkeys(files, BAD))

    paths, failed = _type_errors(tree, files, tmp_path / "w")

    assert failed == {}
    assert paths == sorted(files)


def test_same_file_name_in_different_packages_is_one_run(tmp_path: Path) -> None:
    # pkg_a.main and pkg_b.main are different modules: mypy checks them together, as before
    files = {
        "pkg_a/__init__.py": "",
        "pkg_a/main.py": BAD,
        "pkg_b/__init__.py": "",
        "pkg_b/main.py": GOOD,
    }
    tree = _tree(tmp_path / "tree", files)

    paths, failed = _type_errors(tree, ["pkg_a/main.py", "pkg_b/main.py"], tmp_path / "w")

    assert failed == {}
    assert paths == ["pkg_a/main.py"]
    assert not (tmp_path / "w" / "mypy-cache-1").exists()  # a single mypy run


def test_a_run_mypy_still_refuses_is_a_check_that_could_not_run(tmp_path: Path) -> None:
    tree = _tree(tmp_path / "tree", {"a/main.py": GOOD, "b/main.py": "def broken(:\n"})

    paths, failed = _type_errors(tree, ["a/main.py", "b/main.py"], tmp_path / "w")

    assert set(failed) == {"typecheck"}  # a syntax error stops mypy (exit 2): never a pass
    assert paths == []


def test_duplicate_module_names_no_longer_leave_compliance_incomplete(tmp_path: Path) -> None:
    base = _tree(tmp_path / "base", {"tools/a/main.py": GOOD, "tools/b/main.py": GOOD})
    head = _tree(tmp_path / "head", {"tools/a/main.py": BAD, "tools/b/main.py": GOOD})
    files = ["tools/a/main.py", "tools/b/main.py"]

    result = compliance._score_language(
        "python", files, [], _typecheck_only(), Policy(), tmp_path, "0" * 40,
        (base, head), tmp_path / "work",
    )  # fmt: skip

    assert result.check_errors == []
    assert result.status == "scored"
    assert [(s.finding.path, s.finding.code) for s in result.new] == [
        ("tools/a/main.py", "assignment")
    ]
