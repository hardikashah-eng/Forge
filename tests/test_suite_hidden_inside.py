"""A suite's hidden files must sit inside the suite directory, which its fingerprint covers."""

from pathlib import Path

import pytest

from forge import suite

CHECK = "def test_hidden() -> None:\n    assert True\n"


def _suite(root: Path, source: str) -> Path:
    """A one-case suite ``demo.v1`` under ``root`` whose hidden file is read from ``source``."""
    directory = root / "demo.v1"
    (directory / "hidden").mkdir(parents=True)
    (directory / "hidden" / "test_inside.py").write_text(CHECK)
    (directory / "suite.yaml").write_text(
        "name: demo\n"
        "version: 1\n"
        "cases:\n"
        "  - id: c1\n"
        "    set: regression\n"
        "    repo: repos/demo.bundle\n"
        "    base: abc123\n"
        "    task: fix the bug\n"
        "    check: pytest -q\n"
        "    hidden:\n"
        f"      - source: {source}\n"
        "        target: tests/test_hidden.py\n"
    )
    return directory


def _outside(root: Path) -> Path:
    outside = root / "elsewhere"
    outside.mkdir()
    (outside / "test_outside.py").write_text(CHECK)
    return outside


def test_a_hidden_file_above_the_suite_is_refused(tmp_path: Path) -> None:
    _outside(tmp_path)
    directory = _suite(tmp_path, "../elsewhere/test_outside.py")
    with pytest.raises(suite.SuiteError, match="not inside demo.v1/"):
        suite.load(directory)


def test_an_absolute_hidden_path_is_refused(tmp_path: Path) -> None:
    outside = _outside(tmp_path)
    directory = _suite(tmp_path, str(outside / "test_outside.py"))
    with pytest.raises(suite.SuiteError, match="not inside demo.v1/"):
        suite.load(directory)


def test_a_hidden_file_through_a_linked_folder_is_refused(tmp_path: Path) -> None:
    # The fingerprint's rglob does not descend into a linked folder, so the check behind
    # it could change without changing the fingerprint.
    outside = _outside(tmp_path)
    directory = _suite(tmp_path, "linked/test_outside.py")
    (directory / "linked").symlink_to(outside, target_is_directory=True)
    with pytest.raises(suite.SuiteError, match="not inside demo.v1/"):
        suite.load(directory)


def test_a_hidden_file_linked_to_a_file_outside_is_refused(tmp_path: Path) -> None:
    outside = _outside(tmp_path)
    directory = _suite(tmp_path, "hidden/test_link.py")
    (directory / "hidden" / "test_link.py").symlink_to(outside / "test_outside.py")
    with pytest.raises(suite.SuiteError, match="not inside demo.v1/"):
        suite.load(directory)


def test_paths_that_stay_inside_still_load(tmp_path: Path) -> None:
    directory = _suite(tmp_path, "hidden/../hidden/test_inside.py")
    loaded = suite.load(directory)
    assert loaded.fingerprint == suite.fingerprint(directory)
    assert loaded.resolve(loaded.cases[0].hidden[0].source) == (
        directory / "hidden" / "test_inside.py"
    )


def test_a_link_to_another_file_in_the_suite_still_loads(tmp_path: Path) -> None:
    directory = _suite(tmp_path, "hidden/test_link.py")
    (directory / "hidden" / "test_link.py").symlink_to("test_inside.py")
    assert suite.load(directory).cases[0].hidden[0].source == "hidden/test_link.py"


def test_a_link_loop_is_a_suite_error_not_a_crash(tmp_path: Path) -> None:
    directory = _suite(tmp_path, "hidden/loop.py")
    (directory / "hidden" / "loop.py").symlink_to("loop.py")
    with pytest.raises(suite.SuiteError):
        suite.load(directory)
