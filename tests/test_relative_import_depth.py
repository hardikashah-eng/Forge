"""Relative imports that climb above the repository resolve to nothing, not into a package.

``from .... import x`` in ``a/b/mod.py`` climbs past the repository's top. Before the fix the
anchor was sliced with a negative stop, which wrapped around and resolved it to ``a.x``.
"""

import ast
from pathlib import Path

import pytest

from forge import codemodel, pyast, scorecard
from tests.test_compliance import _commit, _repo


@pytest.mark.parametrize(
    ("module", "source", "is_package"),
    [
        ("a.b.mod", "from .... import x\n", False),
        ("pkg.sub.mod", "from ....common import helper\n", False),
        ("pkg.mod", "from ...shared import util\n", False),
        ("pkg.sub.deep.mod", "from ..... import helpers\n", False),
        ("pkg.sub", "from .... import y\n", True),
        ("mod", "from ..x import y\n", False),
    ],
)
def test_import_above_the_repository_names_nothing(
    module: str, source: str, is_package: bool
) -> None:
    assert pyast.imports(ast.parse(source), module, is_package) == set()


@pytest.mark.parametrize(
    ("module", "source", "is_package", "expected"),
    [
        ("pkg.sub.mod", "from . import a\n", False, {"pkg.sub", "pkg.sub.a"}),
        ("pkg.sub.mod", "from ..b import c\n", False, {"pkg.b", "pkg.b.c"}),
        # One level above the outermost package is the repository's top: kept as before.
        ("pkg.sub.mod", "from ...other import z\n", False, {"other", "other.z"}),
        ("pkg.mod", "from ..other import z\n", False, {"other", "other.z"}),
        ("mod", "from .x import y\n", False, {"x", "x.y"}),
        # A package's __init__ resolves against the package itself.
        ("pkg", "from .x import y\n", True, {"pkg.x", "pkg.x.y"}),
        ("pkg.sub", "from .. import y\n", True, {"pkg", "pkg.y"}),
    ],
)
def test_imports_within_the_repository_are_unchanged(
    module: str, source: str, is_package: bool, expected: set[str]
) -> None:
    assert pyast.imports(ast.parse(source), module, is_package) == expected


def test_code_model_of_a_package_init_drops_an_import_above_the_repository() -> None:
    module = codemodel.parse("pkg/sub/__init__.py", "from .... import legacy\n")

    assert module is not None
    assert module.imports == set()


def test_import_above_the_repository_is_not_an_import_cycle(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "pkg/__init__.py": "",
            "pkg/common.py": "from pkg.sub import mod\n\nVALUE = mod.X\n",
            "pkg/sub/__init__.py": "",
            "pkg/sub/mod.py": "X = 1\n",
        },
        "base",
    )
    # Four dots from pkg/sub/mod.py climb past the repository (a package nested in a larger
    # one): it can't name pkg.common, so there is no pkg.common <-> pkg.sub.mod cycle.
    head = _commit(
        repo, {"pkg/sub/mod.py": "from ....common import helper\n\nX = helper()\n"}, "head"
    )

    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")

    assert d is not None
    assert {s.id: s.raw for s in d.signals}["cycles"] == 0
    assert not [i for i in d.items if i.signal == "cycles"]
    assert d.gate == "pass"
