"""A new Python test that checks its result with an imported helper asserts something.

Projects such as numpy, xarray and astropy import their assertion helpers by name
(``from xarray.testing import assert_identical``). Counting only ``x.assert_*`` calls
flagged those tests as asserting nothing, and held good patches for it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from forge import codemodel
from forge.integrity import check_tests


def _asserts(source: str) -> dict[str, int]:
    module = codemodel.parse("tests/test_example.py", source)
    assert module is not None
    return {t.name: t.asserts for t in module.tests}


@pytest.mark.parametrize(
    "call",
    [
        "assert_identical(result, expected)",
        "assert_array_equal(result, expected)",
        "assert_equal_splitlines(result, expected)",
        "assertCountEqual(result, expected)",
    ],
)
def test_bare_assert_helper_counts(call: str) -> None:
    source = f"def test_it():\n    result = expected = 1\n    {call}\n"
    assert _asserts(source) == {"test_it": 1}


def test_bare_raises_counts() -> None:
    source = "def test_it():\n    with raises(ValueError):\n        int('x')\n"
    assert _asserts(source) == {"test_it": 1}


def test_attribute_helpers_still_count() -> None:
    source = (
        "def test_it():\n"
        "    np.testing.assert_allclose(1, 1)\n"
        "    with pytest.raises(ValueError):\n"
        "        int('x')\n"
    )
    assert _asserts(source) == {"test_it": 2}


@pytest.mark.parametrize(
    "call",
    ["print(result)", "compute(result)", "asserted = check(result)", "my_assert_helper(result)"],
)
def test_other_calls_are_not_assertions(call: str) -> None:
    source = f"def test_it():\n    result = 1\n    {call}\n"
    assert _asserts(source) == {"test_it": 0}


def test_new_test_with_helper_is_not_flagged(tmp_path: Path) -> None:
    base, head = tmp_path / "base", tmp_path / "head"
    (base / "tests").mkdir(parents=True)
    (head / "tests").mkdir(parents=True)
    (base / "tests/test_x.py").write_text("def test_old():\n    assert True is not False\n")
    (head / "tests/test_x.py").write_text(
        "def test_old():\n    assert True is not False\n\n"
        "def test_new():\n    assert_identical(1, 1)\n\n"
        "def test_empty():\n    compute()\n"
    )
    codes = [(f.code, f.snippet) for f in check_tests(base, head, ["tests/test_x.py"], [])]
    assert codes == [("test-without-assertions", "test_empty")]
