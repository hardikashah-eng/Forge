"""Structure: TypeScript relative imports resolve the way TypeScript resolves them.

Under ``moduleResolution`` node16, nodenext or bundler an import names the JavaScript file
the source compiles to (``./b.js`` for ``b.ts``), and ``./dir/index`` names the folder's
index file. Both are relative imports that resolve to a file in the tree, so both are
edges (structure.v2, *Languages*).
"""

import re
from pathlib import Path

import pytest

from forge import codemodel, scorecard
from forge.dimensions import _langs, structure
from tests.test_compliance import _commit, _repo

NODES = {"src/a", "src/b", "src/util", "src/c", "src/m", "index"}


@pytest.mark.parametrize(
    ("imp", "target"),
    [
        ("./b", "src/b"),
        ("./b.ts", "src/b"),
        ("./b.js", "src/b"),
        ("./b.jsx", "src/b"),
        ("./m.mjs", "src/m"),
        ("./c.cjs", "src/c"),
        ("./util", "src/util"),
        ("./util/index", "src/util"),
        ("./util/index.js", "src/util"),
        ("./util/index.ts", "src/util"),
        ("../index.js", "index"),
        ("./missing.js", None),
        ("./b.json", None),
        ("react", None),
    ],
)
def test_relative_import_resolves_like_typescript(imp: str, target: str | None) -> None:
    got = structure._resolve_other(Path("."), "src/a.ts", imp, "typescript", NODES, [])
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
@pytest.mark.parametrize(
    ("to_b", "to_a"),
    [
        ("./b.js", "./a.js"),  # NodeNext: the compiled .js name
        ("./b/index.js", "../a.js"),  # a folder's index, written out
        ("./b/index", "../a"),
    ],
)
def test_new_cycle_through_js_or_index_imports_blocks(tmp_path: Path, to_b: str, to_a: str) -> None:
    repo = _repo(tmp_path)
    b_path = "src/b/index.ts" if "index" in to_b else "src/b.ts"
    base = _commit(
        repo,
        {
            "src/a.ts": f'import {{ b }} from "{to_b}";\nexport const a = b + 1;\n',
            b_path: "export const b = 1;\n",
        },
        "base",
    )
    head = _commit(
        repo,
        {b_path: f'import {{ a }} from "{to_a}";\nexport const b = 1;\nexport const c = a;\n'},
        "head",
    )

    d = scorecard.score(repo, base, head, only=["structure"]).dimension("structure")

    assert d is not None
    assert d.gate == "block"
    assert any("typescript import cycle" in i.message for i in d.items if i.signal == "cycles")
