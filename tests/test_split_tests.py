"""The suite split into 10 parallel suites: CI's matrix and the gate's parallel trusted run."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from forge import standards, testrun

ROOT = Path(__file__).resolve().parent.parent
SUITES = 10


def _shards() -> ModuleType:
    spec = importlib.util.spec_from_file_location("split_tests", ROOT / "tools" / "split_tests.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


shards = _shards()


@pytest.mark.parametrize("count", [1, 3, SUITES])
def test_every_test_file_is_in_exactly_one_suite(count: int) -> None:
    files = shards.find_tests()
    assert Path(__file__) in files and len(files) > SUITES
    suites = shards.split(files, count)
    assert len(suites) == count and all(suites)
    dealt = [path for suite in suites for path in suite]
    assert sorted(dealt) == files  # nothing lost, nothing twice


def test_the_split_is_the_same_every_time_and_in_any_order() -> None:
    files = shards.find_tests()
    assert shards.split(files, SUITES) == shards.split(list(reversed(files)), SUITES)


def test_suites_are_balanced_by_size() -> None:
    files = shards.find_tests()
    totals = [sum(p.stat().st_size for p in s) for s in shards.split(files, SUITES)]
    largest = max(p.stat().st_size for p in files)
    assert max(totals) - min(totals) <= largest


def test_small_files_are_dealt_without_gaps(tmp_path: Path) -> None:
    for name, size in (("test_a.py", 30), ("test_b.py", 20), ("test_c.py", 10), ("x.py", 99)):
        (tmp_path / name).write_text("#" * size, encoding="utf-8")
    files = shards.find_tests(tmp_path)
    assert [p.name for p in files] == ["test_a.py", "test_b.py", "test_c.py"]
    assert [[p.name for p in s] for s in shards.split(files, 2)] == [
        ["test_a.py"], ["test_b.py", "test_c.py"]]  # fmt: skip


@pytest.mark.parametrize("bad", ["0/10", "11/10", "x/10", "3", "3/"])
def test_bad_suite_numbers_are_refused(bad: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert shards.main([bad]) == 2
    assert "split_tests:" in capsys.readouterr().err
    with pytest.raises(ValueError):
        shards.split([], 0)


def test_main_prints_one_suites_files(capsys: pytest.CaptureFixture[str]) -> None:
    printed: list[str] = []
    for index in range(1, SUITES + 1):
        assert shards.main([f"{index}/{SUITES}"]) == 0
        printed += capsys.readouterr().out.split()
    assert sorted(printed) == [p.relative_to(ROOT).as_posix() for p in shards.find_tests()]


def test_ci_runs_every_suite_and_one_check_needs_them_all() -> None:
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    jobs = ci["jobs"]
    assert jobs["tests"]["strategy"]["matrix"]["suite"] == list(range(1, SUITES + 1))
    assert jobs["tests"]["strategy"]["fail-fast"] is False
    run = "\n".join(str(step.get("run", "")) for step in jobs["tests"]["steps"])
    assert f'tools/split_tests.py "${{SUITE}}/{SUITES}"' in run
    summary = jobs["lint-type-test"]
    assert summary["name"] == "Lint, type check, test" and summary["if"] == "always()"
    assert set(summary["needs"]) == {"lint-type", "tests"}


def test_the_gate_runs_forges_own_tests_in_parallel() -> None:
    tests = standards.load("python", ROOT).standards.tests
    assert tests.run is not None and "-n 10" in tests.run and "{report}/junit.xml" in tests.run
    default_setup, _ = testrun.DEFAULTS["pytest"]
    assert tests.setup is not None and tests.setup[: len(default_setup)] == default_setup
    assert any("pytest-xdist==" in step for step in tests.setup)
    assert "tests/**" in tests.paths  # the repo's test paths are kept
