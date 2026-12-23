"""A directory or a dangling link that carries a manifest's name (``package.json``,
``go.mod``, ``requirements-dev.txt``...) is not a manifest: scoring skips it instead of
crashing on the read, and real manifests next to it still count."""

from pathlib import Path

import pytest

from forge import scorecard
from forge.dimensions import structure
from tests.test_compliance import _commit, _repo

PACKAGE_JSON = '{"dependencies": {"left-pad": "1.0.0"}}\n'
GO_MOD = "module example.com/m\n\ngo 1.22\n"


def _link(repo: Path, rel: str, target: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)


def _shape(repo: Path, rel: str, shape: str) -> None:
    """Put something at ``rel`` that has the name but isn't a regular file."""
    if shape == "directory":
        (repo / rel).mkdir(parents=True)
        (repo / rel / "README").write_text("fixture\n", encoding="utf-8")
    elif shape == "dangling link":
        _link(repo, rel, "missing")
    else:  # a link to a directory inside the tree
        (repo / "fixture_dir").mkdir()
        (repo / "fixture_dir" / "README").write_text("fixture\n", encoding="utf-8")
        _link(repo, rel, "../" * rel.count("/") + "fixture_dir")


SHAPES = ["directory", "dangling link", "link to a directory"]
NAMES = ["package.json", "fixtures/go.mod", "web/Cargo.toml", "requirements-dev.txt"]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("name", NAMES)
def test_maintainability_skips_a_manifest_name_that_is_not_a_file(
    tmp_path: Path, name: str, shape: str
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    _shape(repo, name, shape)
    head = _commit(repo, {"src/pkg/geo.py": "X = 1\n", "app/package.json": PACKAGE_JSON}, "head")

    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["dependencies"] == 1  # the real app/package.json still counts


def test_go_modules_skips_a_go_mod_that_is_not_a_file(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    (tree / "lib").mkdir(parents=True)
    (tree / "go.mod").write_text(GO_MOD, encoding="utf-8")
    (tree / "lib" / "go.mod").write_text("module example.com/m/lib\n", encoding="utf-8")
    (tree / "testdata" / "go.mod").mkdir(parents=True)
    (tree / "testdata" / "go.mod" / "README").write_text("fixture\n", encoding="utf-8")
    (tree / "broken").mkdir()
    (tree / "broken" / "go.mod").symlink_to("missing")

    assert structure._go_modules(tree) == [("example.com/m/lib", "lib"), ("example.com/m", ".")]
