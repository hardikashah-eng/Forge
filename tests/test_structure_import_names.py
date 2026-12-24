"""Structure: each imported name is an edge to the longest module it refers to.

`from pkg import mod` names pkg.mod alone, but a name defined in pkg itself
(`from pkg import helper`) is an edge to pkg, even when the same statement or file also
imports a submodule of pkg. Before, any submodule import dropped the edge to pkg, so a
real cycle through a package's ``__init__`` went unseen.
"""

from pathlib import Path

import pytest

from forge import scorecard
from forge.dimensions import DimensionResult, structure
from tests.test_compliance import _commit, _repo

_BASE = {
    "src/app/__init__.py": "settings = {}\n",
    "src/app/models.py": "M = 1\n",
    "src/app/routes.py": "X = 1\n",
}
_INIT = "settings = {}\n\nfrom app import routes  # noqa: E402\n"


def _structure(tmp_path: Path, routes: str, init: str = _INIT) -> DimensionResult:
    repo = _repo(tmp_path)
    base = _commit(repo, dict(_BASE), "base")
    head = _commit(repo, {"src/app/__init__.py": init, "src/app/routes.py": routes}, "head")
    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")
    assert d is not None
    return d


@pytest.mark.parametrize(
    "routes",
    [
        "from app import settings, models\n",  # a value and a submodule in one statement
        "from app import models, settings\n",  # order doesn't matter
        "import app.models\nfrom app import settings\n",  # two statements
        "from app import models\nfrom app import settings\n",
        "from . import settings, models\n",  # relative
        "def load():\n    from app import settings, models\n\n    return settings, models\n",
    ],
)
def test_cycle_through_package_init_blocks_with_a_submodule_import(
    tmp_path: Path, routes: str
) -> None:
    d = _structure(tmp_path, routes)

    assert d.gate == "block"
    assert {s.id: s.raw for s in d.signals}["cycles"] == 1
    assert [i.message for i in d.items if i.signal == "cycles"] == [
        "new import cycle: app → app.routes"
    ]


def test_value_only_import_still_blocks(tmp_path: Path) -> None:
    d = _structure(tmp_path, "from app import settings\n")

    assert d.gate == "block"


def test_submodule_import_alone_is_no_edge_to_the_package(tmp_path: Path) -> None:
    d = _structure(tmp_path, "from app import models\n\nX = models.M\n")

    assert d.gate == "pass"
    assert {s.id: s.raw for s in d.signals}["cycles"] == 0


def test_graph_keeps_an_edge_per_name(tmp_path: Path) -> None:
    files = {
        "pkg/__init__.py": "helper = 1\n",
        "pkg/mod.py": "",
        "pkg/sub/__init__.py": "",
        "pkg/sub/deep.py": "",
        "pkg/user.py": (
            "import os\n"
            "from pkg import helper, mod\n"
            "from pkg.sub import deep\n"
            "from .sub import deep as again\n"
        ),
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    modules = {"pkg": "pkg/__init__.py", "pkg.mod": "pkg/mod.py", "pkg.sub": "pkg/sub/__init__.py",
               "pkg.sub.deep": "pkg/sub/deep.py", "pkg.user": "pkg/user.py"}  # fmt: skip

    graph = structure._graph(tmp_path, modules)

    # pkg for `helper`, pkg.mod and pkg.sub.deep for the submodules; os is outside the repo
    # and `from pkg.sub import deep` is no edge to pkg.sub.
    assert graph["pkg.user"] == {"pkg", "pkg.mod", "pkg.sub.deep"}
