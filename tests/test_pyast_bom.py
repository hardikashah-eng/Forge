"""A Python file that starts with a UTF-8 byte order mark (BOM) parses like one without.

CPython, ruff and mypy accept such a file. ``ast.parse`` on a ``str`` does not, so before the
fix every dimension that reads Python saw the file as unparsable: adding only a BOM to a module
read as removing all of its functions (Breaks BLOCK), and Complexity and Readability reported
"could not be parsed".
"""

from pathlib import Path

from forge import codemodel, pyast, scorecard
from tests.test_compliance import _commit, _repo

BOM = "\ufeff"
LIB = 'def helper(x: int) -> int:\n    """Double ``x``."""\n    return x * 2\n'
APP = 'from pkg.util import helper\n\n\ndef run() -> int:\n    """Run."""\n    return helper(2)\n'


def test_parse_accepts_a_leading_bom() -> None:
    tree = pyast.parse(BOM + LIB)

    assert tree is not None
    assert [f.qualname for f in pyast.functions(tree)] == ["helper"]


def test_a_leading_bom_keeps_line_numbers() -> None:
    plain, marked = pyast.parse(LIB), pyast.parse(BOM + LIB)

    assert plain is not None and marked is not None
    assert [(f.start, f.end) for f in pyast.functions(marked)] == [
        (f.start, f.end) for f in pyast.functions(plain)
    ]


def test_only_one_leading_bom_is_dropped() -> None:
    assert pyast.parse(BOM + BOM + LIB) is None


def test_a_bom_after_the_start_is_still_a_syntax_error() -> None:
    assert pyast.parse("x = 1\n" + BOM + "y = 2\n") is None


def test_codemodel_reads_a_python_file_with_a_bom() -> None:
    module = codemodel.parse("src/pkg/util.py", BOM + LIB)

    assert module is not None
    assert [f.qualname for f in module.functions] == ["helper"]


def _bom_only_change(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {
        "src/pkg/__init__.py": "",
        "src/pkg/util.py": LIB,
        "src/pkg/app.py": APP,
    }
    base = _commit(repo, files, "base")
    head = _commit(repo, {"src/pkg/util.py": BOM + LIB}, "add a BOM")
    return repo, base, head


def test_adding_a_bom_is_not_a_break(tmp_path: Path) -> None:
    repo, base, head = _bom_only_change(tmp_path)

    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")

    assert d is not None
    assert d.gate == "pass"
    assert d.score == 0


def test_complexity_and_readability_read_a_file_with_a_bom(tmp_path: Path) -> None:
    repo, base, head = _bom_only_change(tmp_path)

    card = scorecard.score(repo, base, head, only=["complexity", "readability"])

    for name in ("complexity", "readability"):
        d = card.dimension(name)
        assert d is not None
        assert not any("could not be parsed" in note for note in d.incomplete), name
