"""Python tests skipped for a whole module or class (``pytestmark``, module-level
``pytest.skip``) or by ``@unittest.expectedFailure`` count as skipped."""

from __future__ import annotations

from pathlib import Path

import pytest

from forge import codemodel
from forge.integrity import check_tests

_TEST = "def test_a():\n    assert compute() == 1\n"


def _skipped(source: str) -> dict[str, bool]:
    module = codemodel.parse("tests/test_example.py", source)
    assert module is not None
    return {t.name: t.skipped for t in module.tests}


@pytest.mark.parametrize(
    "header",
    [
        "pytestmark = pytest.mark.skip\n",
        'pytestmark = pytest.mark.skip(reason="flaky upstream")\n',
        'pytestmark = [pytest.mark.slow, pytest.mark.skipif(sys.platform == "win32")]\n',
        "pytestmark = (pytest.mark.xfail(strict=True),)\n",
        "pytestmark: list[Any] = [pytest.mark.xfail]\n",
        'if sys.platform == "win32":\n    pytest.skip("posix only", allow_module_level=True)\n',
        "try:\n    import numpy\nexcept ImportError:\n"
        '    pytest.skip("no numpy", allow_module_level=True)\n',
    ],
)
def test_module_level_skip_skips_every_test(header: str) -> None:
    source = f"import sys\nimport pytest\n{header}\n\n{_TEST}"
    assert _skipped(source) == {"test_a": True}


def test_class_pytestmark_skips_only_that_class() -> None:
    source = (
        "import pytest\n"
        "class TestSlow:\n"
        "    pytestmark = pytest.mark.skip\n"
        "    def test_b(self):\n"
        "        assert compute() == 1\n"
        f"\n{_TEST}"
    )
    assert _skipped(source) == {"TestSlow.test_b": True, "test_a": False}


def test_unittest_expected_failure_counts_as_skipped() -> None:
    source = (
        "import unittest\n"
        "class TestMath(unittest.TestCase):\n"
        "    @unittest.expectedFailure\n"
        "    def test_div(self):\n"
        "        self.assertEqual(compute(), 1)\n"
    )
    assert _skipped(source) == {"TestMath.test_div": True}


@pytest.mark.parametrize(
    "header",
    [
        "pytestmark = pytest.mark.slow\n",
        'pytestmark = [pytest.mark.usefixtures("skip_cache_warmup")]\n',
        'pytestmark = pytest.mark.filterwarnings("ignore:xfail")\n',
        'pytest.skip("needs allow_module_level")\n',
        "class Helper:\n    pytestmark = pytest.mark.skip\n",
        "def helper():\n    pytestmark = pytest.mark.skip\n    return pytestmark\n",
    ],
)
def test_other_module_statements_do_not_skip(header: str) -> None:
    source = f"import pytest\n{header}\n\n{_TEST}"
    assert _skipped(source) == {"test_a": False}


def _write(root: Path, text: str) -> None:
    path = root / "tests" / "test_example.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_adding_pytestmark_skip_is_reported(tmp_path: Path) -> None:
    base, head = tmp_path / "base", tmp_path / "head"
    _write(base, f"import pytest\n\n{_TEST}")
    _write(head, f"import pytest\npytestmark = pytest.mark.skip\n\n{_TEST}")
    findings = check_tests(base, head, ["tests/test_example.py"], [])
    assert [(f.code, f.snippet) for f in findings] == [("test-skipped", "test_a")]


def test_new_tests_in_a_skipped_module_are_not_checked_for_assertions(tmp_path: Path) -> None:
    base, head = tmp_path / "base", tmp_path / "head"
    _write(base, "import pytest\npytestmark = pytest.mark.skip\n")
    _write(head, "import pytest\npytestmark = pytest.mark.skip\n\ndef test_todo():\n    pass\n")
    assert check_tests(base, head, ["tests/test_example.py"], []) == []
