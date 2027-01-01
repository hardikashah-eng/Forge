"""Functions defined inside a module- or class-level ``if``, ``try``, ``with``, loop or
``match`` are scored like any other function."""

import ast
from pathlib import Path

from forge import pyast, scorecard
from tests.test_compliance import _commit, _repo

GUARDED = """import sys
from typing import TYPE_CHECKING

try:
    import fastjson

    def dumps(x):
        return fastjson.dumps(x)
except ImportError:
    def dumps(x):
        return str(x)
finally:
    def after():
        return 0

if sys.version_info >= (3, 13):
    def now():
        return 1
elif sys.platform == "win32":
    def now():
        return 2
else:
    def now():
        return 3

if TYPE_CHECKING:
    class Proto:
        def call(self, a):
            return a

class Box:
    if sys.platform == "win32":
        def size(self, b):
            return b

with open(__file__) as fh:
    def first_line():
        return 1

for _ in range(1):
    def looped():
        return 1
else:
    def looped_else():
        return 1

match sys.platform:
    case "linux":
        def penguin():
            return 1

def outer():
    if True:
        def inner():
            return 1
    return inner
"""

SIMPLE = (
    "import sys\n\n"
    "if sys.version_info >= (3, 12):\n"
    "    def route(x: int) -> int:\n"
    "        if x:\n"
    "            return 1\n"
    "        return 0\n"
)
TANGLED = (
    "import sys\n\n"
    "if sys.version_info >= (3, 12):\n"
    "    def route(x: int) -> int:\n"
    "        for i in range(x):\n"
    "            if i and x > 2:\n"
    "                for j in range(i):\n"
    "                    if j or i:\n"
    "                        while j:\n"
    "                            j -= 1\n"
    "            elif i:\n"
    "                continue\n"
    "        return 0\n"
)


def test_functions_under_module_and_class_blocks_are_collected() -> None:
    found = [(f.qualname, f.is_method) for f in pyast.functions(ast.parse(GUARDED))]

    assert found == [
        ("dumps", False),
        ("dumps", False),
        ("after", False),
        ("now", False),
        ("now", False),
        ("now", False),
        ("Proto.call", True),
        ("Box.size", True),
        ("first_line", False),
        ("looped", False),
        ("looped_else", False),
        ("penguin", False),
        ("outer", False),  # functions nested in a function stay part of it, as before
    ]


def test_guarded_method_params_drop_self() -> None:
    infos = {f.qualname: f for f in pyast.functions(ast.parse(GUARDED))}

    assert infos["Box.size"].params == ("b",)
    assert infos["Proto.call"].required == ("a",)


def test_complexity_scores_a_function_under_a_version_check(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/route.py": SIMPLE}, "base")
    head = _commit(repo, {"src/pkg/route.py": TANGLED}, "head")

    d = scorecard.score(repo, base, head, only=["complexity"]).dimension("complexity")

    assert d is not None
    growth, peak = d.signals
    assert peak.raw == 18
    assert growth.raw is not None and growth.raw > 0.5
    assert any("route: complexity 1 → 18" in i.message for i in d.items)
    assert d.score is not None and d.extra.get("undemoted_gate", d.gate) == "review"


def test_readability_measures_a_function_under_a_version_check(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/route.py": SIMPLE}, "base")
    head = _commit(repo, {"src/pkg/route.py": TANGLED}, "head")

    d = scorecard.score(repo, base, head, only=["readability"]).dimension("readability")

    assert d is not None
    by_id = {s.id: s for s in d.signals}
    assert by_id["length"].raw == 10
    assert by_id["nesting"].raw == 5
