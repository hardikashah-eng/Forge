from pathlib import Path

from forge import scorecard
from tests.test_compliance import _commit, _repo


def test_new_import_cycle_blocks(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "src/pkg/__init__.py": "",
            "src/pkg/a.py": "from pkg import b\n",
            "src/pkg/b.py": "VALUE = 1\n",
        },
        "base",
    )
    head = _commit(repo, {"src/pkg/b.py": "from pkg import a\n\nVALUE = 1\n"}, "head")

    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")

    assert d is not None
    assert d.gate == "block"
    assert any("pkg.a → pkg.b" in i.message for i in d.items if i.signal == "cycles")


def test_layers_internals_and_coupling(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    layers = "layers:\n  - [app.api]\n  - [app.storage]\n"
    base = _commit(
        repo,
        {
            ".forge/layers.yaml": layers,
            "src/app/__init__.py": "",
            "src/app/api/__init__.py": "",
            "src/app/api/views.py": "X = 1\n",
            "src/app/storage/__init__.py": "",
            "src/app/storage/_engine.py": "Y = 2\n",
            "src/app/storage/db.py": "Z = 3\n",
        },
        "base",
    )
    head = _commit(
        repo,
        {"src/app/storage/db.py": "from app.api import views\n\nZ = views.X\n",
         "src/app/api/views.py": "from app.storage import _engine\n\nX = _engine.Y\n"},
        "head",
    )  # fmt: skip

    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["layers"] == 1  # storage imports upward from api
    assert by_id["internals"] == 1  # api reaches into storage._engine
    assert by_id["coupling"] == 2
    assert by_id["cycles"] == 0
    assert d.gate == "pass"


def test_clean_change_scores_100(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/a.py": "X = 1\n"}, "base")
    head = _commit(repo, {"src/pkg/a.py": "X = 2\n"}, "head")

    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")

    assert d is not None
    assert d.score == 100
    assert d.gate == "pass"
