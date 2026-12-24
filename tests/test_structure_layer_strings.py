"""A layer in .forge/layers.yaml written as a plain string is one module prefix."""

from pathlib import Path

import pytest

from forge import scorecard
from tests.test_compliance import _commit, _repo

_BASE = {
    "src/app/__init__.py": "",
    "src/app/api/__init__.py": "",
    "src/app/api/views.py": "X = 1\n",
    "src/app/cli/__init__.py": "",
    "src/app/cli/main.py": "Y = 1\n",
    "src/app/storage/__init__.py": "",
    "src/app/storage/db.py": "Z = 3\n",
}


def _layer_breaks(tmp_path: Path, layers: str, imports: str) -> float | None:
    repo = _repo(tmp_path)
    base = _commit(repo, {".forge/layers.yaml": layers, **_BASE}, "base")
    head = _commit(repo, {"src/app/storage/db.py": f"{imports}\n\nZ = 3\n"}, "head")
    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")
    assert d is not None
    return {s.id: s.raw for s in d.signals}["layers"]


@pytest.mark.parametrize(
    ("layers", "imports"),
    [
        # every layer a plain string
        ("layers:\n  - app.api\n  - app.storage\n", "from app.api import views"),
        # a list layer above a plain-string layer
        ("layers:\n  - [app.api, app.cli]\n  - app.storage\n", "from app.cli import main"),
        # a plain-string layer above a list layer
        ("layers:\n  - app.api\n  - [app.storage, app.cli]\n", "from app.api import views"),
    ],
)
def test_plain_string_layer_is_one_prefix(tmp_path: Path, layers: str, imports: str) -> None:
    assert _layer_breaks(tmp_path, layers, imports) == 1


def test_list_layers_unchanged(tmp_path: Path) -> None:
    layers = "layers:\n  - [app.api]\n  - [app.storage]\n"
    assert _layer_breaks(tmp_path, layers, "from app.api import views") == 1


def test_downward_import_through_string_layers_is_allowed(tmp_path: Path) -> None:
    layers = "layers:\n  - app.storage\n  - app.api\n"
    assert _layer_breaks(tmp_path, layers, "from app.api import views") == 0
