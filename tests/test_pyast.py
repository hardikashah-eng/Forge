import ast

from forge import pyast


def _fn(src: str) -> pyast.FunctionNode:
    node = ast.parse(src).body[0]
    assert isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    return node


def test_cognitive_complexity_counts_nesting() -> None:
    flat = _fn("def f(x):\n    if x:\n        return 1\n    return 0\n")
    nested = _fn(
        "def f(xs):\n"
        "    for x in xs:\n"  # +1
        "        if x and x > 1:\n"  # +2 (nesting 1), +1 boolean sequence
        "            return x\n"
        "        elif x:\n"  # +1
        "            continue\n"
        "    return 0\n"
    )
    assert pyast.cognitive_complexity(flat) == 1
    assert pyast.cognitive_complexity(nested) == 5


def test_max_nesting() -> None:
    fn = _fn("def f(x):\n    if x:\n        for i in x:\n            pass\n")
    assert pyast.max_nesting(fn) == 2


def test_module_names_and_relative_imports() -> None:
    assert pyast.module_name("src/pkg/sub/mod.py") == "pkg.sub.mod"
    assert pyast.module_name("pkg/__init__.py") == "pkg"
    tree = ast.parse("from . import a\nfrom ..b import c\nimport os\n")
    found = pyast.imports(tree, "pkg.sub.mod")
    assert {"pkg.sub", "pkg.sub.a", "pkg.b", "pkg.b.c", "os"} <= found


def test_functions_and_required_params() -> None:
    tree = ast.parse(
        "def a(x, y=1, *, z):\n    pass\n\nclass K:\n    def m(self, q):\n        '''doc'''\n"
    )
    infos = {f.qualname: f for f in pyast.functions(tree)}
    assert infos["a"].required == ("x", "z")
    assert infos["K.m"].params == ("q",)
    assert infos["K.m"].has_doc
