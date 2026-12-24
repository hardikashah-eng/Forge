"""Structure: TypeScript declaration files are nodes named without ``.d.ts``.

A declaration file's extension is ``.d.ts`` (or ``.d.mts``, ``.d.cts``), and TypeScript
resolves ``./types`` to ``types.d.ts``. Structure v2 makes a TypeScript node "a file without
its extension" and an edge "a relative import that resolves to a file in the tree", so an
import of a declaration file is an edge, ``import type`` included (structure.v2, *Languages*).
"""

import re
from pathlib import Path

import pytest

from forge import codemodel, scorecard
from forge.dimensions import _langs, structure
from tests.test_compliance import _commit, _repo


@pytest.mark.parametrize(
    ("rel", "node"),
    [
        ("src/types.d.ts", "src/types"),
        ("src/types.d.mts", "src/types"),
        ("src/types.d.cts", "src/types"),
        ("src/util/index.d.ts", "src/util"),
        ("src/a.ts", "src/a"),
        ("src/a.tsx", "src/a"),
        ("src/a.mts", "src/a"),
        ("src/cad.ts", "src/cad"),  # ends in "d.ts" but isn't a declaration file
    ],
)
def test_declaration_file_node_drops_its_whole_extension(rel: str, node: str) -> None:
    assert structure._node_of(Path("."), rel, "typescript") == node


@pytest.mark.parametrize(
    ("files", "imp", "target"),
    [
        (["src/a.ts", "src/types.d.ts"], "./types", "src/types"),
        (["src/a.ts", "src/types.d.mts"], "./types", "src/types"),
        (["src/a.ts", "src/types.d.cts"], "./types", "src/types"),
        (["src/a.ts", "src/util/index.d.ts"], "./util", "src/util"),
        (["src/a.ts", "lib/api.d.ts"], "../lib/api", "lib/api"),
        (["src/a.ts", "src/types.d.ts"], "./other", None),
    ],
)
def test_relative_import_reaches_a_declaration_file(
    files: list[str], imp: str, target: str | None
) -> None:
    nodes = {structure._node_of(Path("."), rel, "typescript") for rel in files}
    got = structure._resolve_other(Path("."), "src/a.ts", imp, "typescript", nodes, [])
    assert got == target


def _fake_module(rel: str, text: str) -> codemodel.Module:
    module = codemodel.Module(language="typescript", path=rel)
    module.imports = set(re.findall(r'from "([^"]+)"', text))
    return module


@pytest.fixture
def ts_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read TypeScript imports with a regex, so the test needs no tree-sitter grammar."""

    def tree_module(tree: Path, rel: str) -> codemodel.Module | None:
        path = tree / rel
        return _fake_module(rel, path.read_text(encoding="utf-8")) if path.is_file() else None

    monkeypatch.setattr(_langs, "tree_module", tree_module)


@pytest.mark.usefixtures("ts_imports")
@pytest.mark.parametrize("decl", ["src/types.d.ts", "src/types.d.mts", "src/types.d.cts"])
def test_new_cycle_through_a_declaration_file_blocks(tmp_path: Path, decl: str) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "src/a.ts": 'import type { T } from "./types";\nexport const a: T = 1;\n',
            decl: "export type T = number;\n",
        },
        "base",
    )
    head = _commit(
        repo,
        {decl: 'import type { A } from "./a";\nexport type T = number;\nexport type U = A;\n'},
        "head",
    )

    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")

    assert d is not None
    assert d.gate == "block"
    cycles = [i.message for i in d.items if i.signal == "cycles"]
    assert cycles == ["new typescript import cycle: src/a → src/types"]


@pytest.mark.usefixtures("ts_imports")
def test_new_edge_into_a_declaration_file_counts(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "src/app/main.ts": "export const main = 1;\n",
            "src/api/types.d.ts": "export type Api = string;\n",
        },
        "base",
    )
    head = _commit(
        repo,
        {
            "src/app/main.ts": (
                'import type { Api } from "../api/types";\nexport const main: Api = "x";\n'
            )
        },
        "head",
    )

    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")

    assert d is not None
    coupling = [i.message for i in d.items if i.signal == "coupling"]
    assert coupling == ["new dependency src/app/main → src/api/types"]
