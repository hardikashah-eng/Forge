"""Public API defined under a module- or class-level ``if``, ``try`` or ``with`` is public API."""

import ast
from pathlib import Path

from forge import pyast, scorecard
from tests.test_compliance import _commit, _repo

GUARDED = (
    "import sys\n"
    "from typing import TYPE_CHECKING\n\n"
    "try:\n"
    "    from ujson import loads\n"
    "except ImportError:\n\n"
    "    def loads(text: str) -> object:\n"
    '        """Fallback loader."""\n'
    "        return text\n\n\n"
    "if sys.version_info >= (3, 12):\n\n"
    "    class Parser:\n"
    '        """Parses."""\n\n'
    "        def parse(self, text: str) -> int:\n"
    "            return len(text)\n\n"
    "        if sys.platform == 'win32':\n\n"
    "            def native(self) -> None:\n"
    "                pass\n\n"
    "        def _hidden(self) -> None:\n"
    "            pass\n\n\n"
    "if TYPE_CHECKING:\n\n"
    "    def typed(x: int) -> int: ...\n\n\n"
    "with open(__file__) as _f:\n\n"
    "    def opened() -> None:\n"
    "        pass\n\n\n"
    "if __name__ == '__main__':\n\n"
    "    def main() -> None:\n"
    "        pass\n\n"
    "else:\n\n"
    "    def imported() -> None:\n"
    "        pass\n"
)

LIB = (
    "try:\n"
    "    import ujson as json\n"
    "except ImportError:\n"
    "    import json\n\n"
    "    def fetch(url: str) -> str:\n"
    "        return json.dumps(url)\n\n\n"
    "if True:\n\n"
    "    def parse(text: str) -> int:\n"
    "        return len(text)\n"
)
USER = "from pkg.lib import fetch, parse\n\nX = parse(fetch('a'))\n"


def _base(tmp_path: Path) -> tuple[Path, str]:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {
        "src/pkg/__init__.py": "",
        "src/pkg/lib.py": LIB,
        "src/pkg/app.py": USER,
    }
    return repo, _commit(repo, files, "base")


def test_guarded_definitions_are_public_symbols() -> None:
    names = set(pyast.public_symbols(ast.parse(GUARDED)))

    assert names == {
        "loads",
        "Parser",
        "Parser.parse",
        "Parser.native",
        "typed",
        "opened",
        "imported",
    }


def test_a_name_defined_in_two_branches_keeps_the_last() -> None:
    src = (
        "import sys\n\n"
        "if sys.version_info >= (3, 13):\n"
        "    def f(a): ...\n"
        "else:\n"
        "    def f(a, b): ...\n"
    )

    node = pyast.public_symbols(ast.parse(src))["f"]

    assert isinstance(node, ast.FunctionDef)
    assert [a.arg for a in node.args.args] == ["a", "b"]


def test_removing_a_guarded_function_with_callers_blocks(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {"src/pkg/lib.py": "import json\n"}, "head")

    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")

    assert d is not None
    assert d.gate == "block"
    assert d.extra["count"] == 2
    messages = {i.message for i in d.items}
    assert "public fetch was removed (used in src/pkg/app.py)" in messages
    assert "public parse was removed (used in src/pkg/app.py)" in messages


def test_a_guarded_signature_change_is_a_break(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    changed = LIB.replace("def fetch(url: str)", "def fetch(url: str, timeout: float)")
    head = _commit(repo, {"src/pkg/lib.py": changed}, "head")

    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")

    assert d is not None
    assert d.gate == "block"
    assert any("fetch: new required parameter timeout" in i.message for i in d.items)


def test_a_main_guard_function_is_not_api(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    script = "if __name__ == '__main__':\n\n    def main() -> None:\n        pass\n\n    main()\n"
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/cli.py": script}, "base")
    head = _commit(repo, {"src/pkg/cli.py": "print('hi')\n"}, "head")

    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")

    assert d is not None
    assert d.gate == "pass"
    assert d.extra.get("count", 0) == 0


def test_new_guarded_public_function_counts_for_docs(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    code = (
        'def area(w: int, h: int) -> int:\n    """Area."""\n    return w * h\n\n\n'
        "try:\n    import numpy\nexcept ImportError:\n\n"
        "    def perimeter(w: int, h: int) -> int:\n        return 2 * (w + h)\n"
    )
    head = _commit(repo, {"src/pkg/geo.py": code}, "head")

    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")

    assert d is not None
    assert {s.id: s.raw for s in d.signals}["docs"] == 0.5
    assert any("new public perimeter has no docstring" in i.message for i in d.items)
