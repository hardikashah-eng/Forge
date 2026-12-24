"""Same-named Python functions (property accessors, @overload stubs, redefinitions) are paired
one to one between base and head, not collapsed to whichever comes last."""

import ast
from pathlib import Path

from forge import pyast, scorecard
from forge.dimensions import DimensionResult
from tests.test_compliance import _commit, _repo

SETTER = (
    "        if v < 0:\n"
    "            raise ValueError(v)\n"
    "        if v > 9 and v != 10:\n"
    "            v = 9\n"
    "        self._x = v\n"
)  # cognitive complexity 3
PLAIN_GETTER = "        return self._x\n"
TANGLED_GETTER = (
    "        if self._x:\n"
    "            if self._y:\n"
    "                return 1\n"
    "        return self._x\n"
)  # cognitive complexity 3


def _box(getter: str, setter: str = SETTER) -> str:
    return (
        "class Box:\n"
        "    @property\n"
        "    def x(self) -> int:\n" + getter + "\n"
        "    @x.setter\n"
        "    def x(self, v: int) -> None:\n" + setter
    )


OVERLOADS = (
    "from typing import overload\n\n\n"
    "@overload\n"
    "def f(x: int) -> int: ...\n\n\n"
    "@overload\n"
    "def f(x: {second}) -> {second}: ...\n\n\n"
    "def f(x):\n"
    "    if x and x != 1:\n"
    "        if x:\n"
    "            return x\n"
    "    return x\n"
)  # the implementation's cognitive complexity is 4


def _score(tmp_path: Path, before: str, after: str, dim: str, extra: str = "") -> DimensionResult:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {"src/pkg/__init__.py": "", "src/pkg/mod.py": before}
    base = _commit(repo, files, "base")
    head = _commit(repo, {"src/pkg/mod.py": after + extra}, "head")
    d = scorecard.score(repo, base, head, only=[dim]).dimension(dim)
    assert d is not None
    return d


def test_keyed_keeps_every_same_named_function() -> None:
    tree = ast.parse(_box(PLAIN_GETTER) + "\n\n" + OVERLOADS.format(second="str"))
    keys = list(pyast.keyed(pyast.functions(tree)))
    assert keys == ["Box.x", "Box.x@setter", "f@overload", "f@overload#2", "f"]


def test_keyed_leaves_unique_names_as_qualified_names() -> None:
    tree = ast.parse("def a():\n    pass\n\n\nclass C:\n    def b(self):\n        pass\n")
    fns = pyast.functions(tree)
    assert pyast.keyed(fns) == {f.qualname: f for f in fns}


def test_keyed_numbers_a_redefinition() -> None:
    tree = ast.parse("def g():\n    return 1\n\n\ndef g():\n    return 2\n")
    assert list(pyast.keyed(pyast.functions(tree))) == ["g", "g#2"]


def test_getter_growth_is_not_hidden_by_its_setter(tmp_path: Path) -> None:
    d = _score(tmp_path, _box(PLAIN_GETTER), _box(TANGLED_GETTER), "complexity")

    growth, _ = d.signals
    assert growth.raw == 3.0  # 0 → 3; on main the getter was compared with the setter: 3 → 3
    assert [i.message for i in d.items] == ["Box.x: complexity 0 → 3"]


def test_getter_edit_is_not_a_drop_from_the_setter(tmp_path: Path) -> None:
    d = _score(tmp_path, _box(PLAIN_GETTER), _box("        return self._x + 0\n"), "complexity")

    growth, _ = d.signals
    assert growth.raw == 0.0  # on main: the setter's 3 → the getter's 0, a -100% "growth"
    assert d.items == []


def test_editing_an_overload_stub_is_not_compared_with_the_implementation(tmp_path: Path) -> None:
    d = _score(
        tmp_path, OVERLOADS.format(second="str"), OVERLOADS.format(second="bytes"), "complexity"
    )

    growth, _ = d.signals
    assert growth.raw == 0.0  # on main: the implementation's 4 → the stub's 0
    assert d.items == []


def test_reformatted_getter_is_fluff_beside_its_setter(tmp_path: Path) -> None:
    reformatted = _box("        return (\n            self._x\n        )\n")
    d = _score(tmp_path, _box(PLAIN_GETTER), reformatted, "scope", extra="\n\nLIMIT = 3\n")

    assert any(i.message.startswith("Box.x: ") and "reformatted" in i.message for i in d.items)
