"""An ``elif`` is a branch of its ``if``; an ``if`` inside ``else:`` is nested in it.

Python's syntax tree is the same for both, so ``pyast`` tells them apart by column.
"""

import ast
from pathlib import Path

from forge import codemodel, pyast, scorecard
from tests.test_compliance import _commit, _repo

DISPATCH = (
    "def kind(x: int) -> str:\n"
    "    if x == 1:\n"  # +1
    "        return 'one'\n"
    + "".join(f"    elif x == {n}:\n        return '{n}'\n" for n in range(2, 7))  # +1 each
    + "    else:\n"  # +1
    "        return 'many'\n"
)

ELSE_IF = (
    "def pick(a: bool, b: bool, c: bool) -> int:\n"
    "    if a:\n"  # +1
    "        return 1\n"
    "    else:\n"  # +1
    "        if b:\n"  # +2 (nesting 1)
    "            if c:\n"  # +3 (nesting 2)
    "                return 2\n"
    "    return 3\n"
)


def _fn(src: str) -> pyast.FunctionNode:
    node = ast.parse(src).body[0]
    assert isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    return node


def test_an_elif_chain_is_one_level_deep() -> None:
    assert pyast.max_nesting(_fn(DISPATCH)) == 1
    assert pyast.cognitive_complexity(_fn(DISPATCH)) == 7


def test_elif_inside_a_loop_stays_at_the_loop_body_level() -> None:
    fn = _fn(
        "def f(xs):\n"
        "    for x in xs:\n"
        "        if x:\n"
        "            pass\n"
        "        elif x is None:\n"
        "            pass\n"
        "        elif x == 0:\n"
        "            with open(x) as fh:\n"
        "                pass\n"
    )
    assert pyast.max_nesting(fn) == 3  # for > elif (same level as its if) > with


def test_an_if_inside_else_is_nested() -> None:
    assert pyast.max_nesting(_fn(ELSE_IF)) == 3
    assert pyast.cognitive_complexity(_fn(ELSE_IF)) == 7


def test_else_with_more_than_an_if_is_unchanged() -> None:
    fn = _fn(
        "def f(a, b):\n"
        "    if a:\n"  # +1
        "        return 1\n"
        "    else:\n"  # +1
        "        a = b\n"
        "        if b:\n"  # +2 (nesting 1)
        "            return 2\n"
        "    return 3\n"
    )
    assert pyast.max_nesting(fn) == 2
    assert pyast.cognitive_complexity(fn) == 4


def test_elif_branch_tells_the_two_apart() -> None:
    chained = ast.parse("if a:\n    pass\nelif b:\n    pass\n").body[0]
    nested = ast.parse("if a:\n    pass\nelse:\n    if b:\n        pass\n").body[0]
    plain = ast.parse("if a:\n    pass\nelse:\n    pass\n").body[0]
    assert isinstance(chained, ast.If) and isinstance(nested, ast.If)
    assert isinstance(plain, ast.If)
    assert pyast.elif_branch(chained) is chained.orelse[0]
    assert pyast.elif_branch(nested) is None
    assert pyast.elif_branch(plain) is None


def test_code_model_reports_the_same_for_python() -> None:
    module = codemodel.parse("src/pkg/kinds.py", DISPATCH + "\n\n" + ELSE_IF)
    assert module is not None
    by_name = {f.name: f for f in module.functions}
    assert (by_name["kind"].nesting, by_name["kind"].complexity) == (1, 7)
    assert (by_name["pick"].nesting, by_name["pick"].complexity) == (3, 7)


def test_readability_does_not_flag_an_elif_chain_as_deep(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/kinds.py": DISPATCH}, "head")

    d = scorecard.score(repo, base, head, only=["readability"]).dimension("readability")

    assert d is not None
    nesting = next(s for s in d.signals if s.id == "nesting")
    assert nesting.raw == 1
    assert not [i for i in d.items if i.signal == "nesting"]


def test_complexity_counts_an_if_inside_else_as_nested(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/pick.py": ELSE_IF}, "head")

    d = scorecard.score(repo, base, head, only=["complexity"]).dimension("complexity")

    assert d is not None
    peak = next(s for s in d.signals if s.id == "peak")
    assert peak.raw == 7
    assert any("new pick: complexity 7" in i.message for i in d.items)
