"""Per-test coverage map: the teardown of a fixture wider than one test (module, class,
package or session scope) runs outside any one test, like its setup, so its lines go to
the session record and not to whichever test happened to use the fixture last."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from forge import covmap, mutation
from forge.context import open_context
from tests.test_compliance import _commit, _repo

HELPERS = (
    "def setup_state() -> dict[str, bool]:\n"  # line 1
    '    return {"open": True}\n'  # line 2: runs in setups
    "\n\ndef close_state(state: dict[str, bool]) -> None:\n"  # line 5
    '    state["open"] = False\n'  # line 6: runs only in teardowns
    "\n\ndef in_test() -> int:\n"  # line 9
    "    return 1\n"  # line 10: runs only in a test body
)
CONFTEST = (
    "import pytest\n\nimport helpers\n\n\n"
    '@pytest.fixture(scope="session")\n'
    "def sess():\n"
    "    state = helpers.setup_state()\n"
    "    yield state\n"
    "    helpers.close_state(state)\n"  # line 10
)
MODULE_TESTS = (
    "import pytest\n\nimport helpers\n\n\n"
    '@pytest.fixture(scope="module")\n'
    "def mod():\n"
    "    state = helpers.setup_state()\n"
    "    yield state\n"
    "    helpers.close_state(state)\n"  # line 10
    "\n\ndef test_first(mod, sess) -> None:\n"
    '    assert mod["open"]\n'
    "\n\ndef test_last(mod, sess) -> None:\n"
    '    assert sess["open"] and helpers.in_test() == 1\n'
)
CLASS_TESTS = (
    "import pytest\n\nimport helpers\n\n\n"
    '@pytest.fixture(scope="class")\n'
    "def kept(request):\n"
    "    state = helpers.setup_state()\n"
    "    request.addfinalizer(lambda: helpers.close_state(state))\n"  # line 9
    "    return state\n"
    "\n\nclass TestKept:\n"
    "    def test_one(self, kept) -> None:\n"
    '        assert kept["open"]\n'
    "\n    def test_two(self, kept) -> None:\n"
    '        assert kept["open"]\n'
)
FUNCTION_TESTS = (
    "import pytest\n\nimport helpers\n\n\n"
    "@pytest.fixture\n"
    "def each():\n"
    "    state = helpers.setup_state()\n"
    "    yield state\n"
    "    helpers.close_state(state)\n"
    "\n\ndef test_each(each) -> None:\n"
    '    assert each["open"]\n'
)


def _project(tmp_path: Path, files: dict[str, str]) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    for name, text in {"helpers.py": HELPERS, "conftest.py": CONFTEST, **files}.items():
        (project / name).write_text(text)
    return project


def _records(
    tmp_path: Path, project: Path, tracer: str
) -> tuple[dict[str, dict[str, list[int]]], dict[str, list[int]]]:
    out = tmp_path / f"out-{tracer or 'default'}.jsonl"
    plugin = covmap.install_plugin(tmp_path)
    env = {**os.environ, **covmap.plugin_env(plugin, out, root=project),
           "FORGE_COVMAP_TRACER": tracer}  # fmt: skip
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                          cwd=project, env=env, capture_output=True, text=True,
                          check=False)  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    tests, session = covmap.read_records(out)
    assert session is not None
    return {r["test"]: r["lines"] for r in tests}, session["lines"]


@pytest.mark.parametrize("tracer", ["", "settrace"])
def test_module_and_session_teardown_lines_are_shared(tmp_path: Path, tracer: str) -> None:
    project = _project(tmp_path, {"test_mod.py": MODULE_TESTS})
    by_test, shared = _records(tmp_path, project, tracer)
    assert 6 in shared["helpers.py"]  # close_state ran in two teardowns
    assert 10 in shared["conftest.py"]  # the session fixture's code after `yield`
    assert 10 in shared["test_mod.py"]  # the module fixture's code after `yield`
    # ...and none of it is charged to the test that happened to run last
    assert by_test["test_mod.py::test_last"] == {"helpers.py": [10], "test_mod.py": [18]}
    assert by_test["test_mod.py::test_first"] == {"test_mod.py": [14]}


@pytest.mark.parametrize("tracer", ["", "settrace"])
def test_a_wide_fixtures_added_finalizer_is_shared(tmp_path: Path, tracer: str) -> None:
    project = _project(tmp_path, {"test_cls.py": CLASS_TESTS})
    by_test, shared = _records(tmp_path, project, tracer)
    assert 6 in shared["helpers.py"]
    assert 9 in shared["test_cls.py"]  # the lambda handed to request.addfinalizer
    assert "helpers.py" not in by_test["test_cls.py::TestKept::test_two"]


def test_a_function_fixtures_teardown_stays_with_its_test(tmp_path: Path) -> None:
    project = _project(tmp_path, {"test_fn.py": FUNCTION_TESTS})
    by_test, shared = _records(tmp_path, project, "")
    assert by_test["test_fn.py::test_each"]["helpers.py"] == [2, 6]
    assert 6 not in shared["helpers.py"]


# ── what it changes for `forge mutate --select coverage` ────────────────────────────

LEDGER = (
    'OPEN = {"n": 0}\n'  # line 1
    "\n\ndef acquire() -> None:\n"  # line 4
    '    OPEN["n"] += 1\n'  # line 5: runs in the fixture's setup
    "\n\ndef release() -> None:\n"  # line 8
    '    OPEN["n"] -= 1\n'  # line 9: runs only in the fixture's teardown
)
USES_IT = (
    "import pytest\n\nimport ledger\n\n\n"
    '@pytest.fixture(scope="module")\n'
    "def opened():\n    ledger.acquire()\n    yield\n    ledger.release()\n\n\n"
    'def test_uses_it(opened) -> None:\n    assert ledger.OPEN["n"] == 1\n'
)
NOTHING_LEFT = (
    'import ledger\n\n\ndef test_nothing_left_open() -> None:\n    assert ledger.OPEN["n"] == 0\n'
)


def test_a_mutant_in_wide_teardown_code_runs_the_whole_suite(tmp_path: Path) -> None:
    """A mutant in release() is caught only by a later module's test: with the teardown
    charged to `test_uses_it`, coverage selection ran that test alone and the mutant
    survived, though the whole suite kills it."""
    repo = _repo(tmp_path)
    # test files the PR changes run as on the base, so the PR's tests are new files
    base = _commit(repo, {"ledger.py": "", "tests/test_m.py": "def test_x() -> None:\n    pass\n"},
                   "base")  # fmt: skip
    head = _commit(repo, {"ledger.py": LEDGER, "tests/test_a.py": USES_IT,
                          "tests/test_z.py": NOTHING_LEFT}, "head")  # fmt: skip
    verdicts: dict[str, Any] = {}
    for selection in ("full", "coverage"):
        with open_context(repo, base, head) as ctx:
            evidence = mutation.collect(ctx, timeout=300, mutant_timeout=60,
                                        selection=selection)  # fmt: skip
        assert evidence.status == "measured", evidence.reason
        verdicts[selection] = {m.line: (m.outcome, m.tests_run) for m in evidence.mutants}
    assert verdicts["full"][9][0] == "killed"
    assert verdicts["coverage"][9] == ("killed", None)  # the whole suite, as for setup code
    assert {k: v[0] for k, v in verdicts["coverage"].items()} == {
        k: v[0] for k, v in verdicts["full"].items()
    }
