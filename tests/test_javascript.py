"""JavaScript (.js, .mjs, .cjs, .jsx) in the code model and every quality dimension.

The code model reads JavaScript as TypeScript's untyped subset, so each dimension measures a
JavaScript file exactly as it measures a TypeScript one (roadmap step 2a).
"""

from pathlib import Path

import pytest

from forge import codemodel, scorecard
from forge.context import open_context
from forge.dimensions import DimensionResult, _langs
from forge.scorecard import Scorecard
from tests.test_compliance import _commit as _commit_msg
from tests.test_compliance import _repo

QUALITY = (
    "breaks",
    "complexity",
    "maintainability",
    "readability",
    "reusability",
    "risk",
    "scope",
    "structure",
)


def _commit(repo: Path, files: dict[str, str | None], message: str = "change") -> str:
    return _commit_msg(repo, files, message)


def _score(repo: Path, base: str, head: str, dim: str) -> DimensionResult:
    card = scorecard.score(repo, base, head, only=[dim])
    result = card.dimension(dim)
    assert result is not None
    return result


def _messages(result: DimensionResult, signal: str) -> list[str]:
    return [i.message for i in result.items if i.signal == signal]


# ── code model ─────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("suffix", [".js", ".mjs", ".cjs", ".jsx"])
def test_javascript_suffixes_parse_as_typescript(suffix: str) -> None:
    assert codemodel.language_of(f"src/a{suffix}") == "javascript"
    assert _langs.language(f"src/a{suffix}") == "typescript"
    module = codemodel.parse(f"src/a{suffix}", "export function add(a, b = 1) { return a + b }\n")
    assert module is not None and module.language == "typescript"
    (add,) = module.functions
    assert (add.qualname, add.is_public, add.params, add.required) == (
        "add",
        True,
        ("a", "b"),
        ("a",),
    )


def test_typescript_and_other_suffixes_unchanged() -> None:
    assert codemodel.language_of("a.ts") == "typescript"
    assert codemodel.language_of("a.tsx") == "typescript"
    assert codemodel.language_of("a.json") is None
    assert codemodel.language_of("a.jsonc") is None


def test_jsx_parses_in_a_plain_js_file() -> None:
    source = (
        "const Button = ({ label }) => <button onClick={() => go(label)}>{label}</button>;\n"
        "export function App() {\n  if (ready) {\n    return <Button label='x' />;\n  }\n"
        "  return null;\n}\n"
    )
    module = codemodel.parse("src/App.js", source)
    assert module is not None
    functions = {f.qualname: f for f in module.functions}
    assert set(functions) == {"Button", "App"}
    assert functions["App"].is_public and functions["App"].complexity == 1


def test_jest_tests_in_javascript() -> None:
    source = (
        "import { add } from './a';\n"
        "describe('add', () => {\n"
        "  it('adds', () => { expect(add(1, 2)).toBe(3); });\n"
        "  it.skip('later', () => {});\n"
        "  test('trivial', () => { expect(true).toBe(true); });\n"
        "});\n"
    )
    module = codemodel.parse("src/a.test.js", source)
    assert module is not None
    tests = {t.name: t for t in module.tests}
    assert set(tests) == {"add › adds", "add › later", "add › trivial"}
    assert tests["add › later"].skipped
    assert tests["add › trivial"].trivial == 1
    assert module.imports == {"./a"}


def test_generated_javascript_is_never_scored() -> None:
    for path in ("public/app.min.js", "static/vendor.bundle.js", "web/main.chunk.js"):
        assert _langs.language(path) is None
    assert _langs.language("public/app.js") == "typescript"


@pytest.mark.parametrize(
    ("path", "is_test"),
    [
        ("src/a.test.js", True),
        ("src/a.spec.mjs", True),
        ("src/a.test.cjs", True),
        ("src/App.spec.jsx", True),
        ("src/__tests__/a.js", True),
        ("tests/helpers.js", True),  # the TypeScript standards' test folders
        ("src/a.js", False),
        ("src/testing.js", False),
    ],
)
def test_javascript_test_files(tmp_path: Path, path: str, is_test: bool) -> None:
    repo = _repo(tmp_path)
    sha = _commit(repo, {"README.md": "x\n"})
    with open_context(repo, sha, sha) as ctx:
        assert _langs.is_test_file(ctx, path) is is_test


# ── every quality dimension ────────────────────────────────────────────────────────────


def test_complexity_growth_in_javascript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    simple = "export function f(x) {\n  return x;\n}\n"
    nested = (
        "export function f(x) {\n  for (let i = 0; i < x; i++) {\n    if (i > 2) {\n"
        "      if (i % 2 === 0) {\n        return i;\n      }\n    }\n  }\n  return x;\n}\n"
    )
    base = _commit(repo, {"src/m.mjs": simple})
    head = _commit(repo, {"src/m.mjs": nested})
    result = _score(repo, base, head, "complexity")
    assert any("f: complexity 0 → 6" in m for m in _messages(result, "growth"))
    assert result.score is not None and result.score > 0


def test_readability_naming_in_javascript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"README.md": "x\n"})
    head = _commit(
        repo,
        {
            "src/a.js": "export function do_thing() {}\nexport function doThing() {}\n",
            "src/App.jsx": "export function App() { return null; }\n",
            "src/legacy.cjs": "function Point(x) { this.x = x; }\nmodule.exports = Point;\n",
        },
    )
    naming = _messages(_score(repo, base, head, "readability"), "naming")
    assert sorted(m.split(":")[0] for m in naming) == ["do_thing"]  # components are fine


def test_scope_dead_code_in_javascript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "src/lib.js": "export function used(x) {\n  return x + 1;\n}\n",
            "src/main.js": "import { used } from './lib';\nused(1);\n",
        },
    )
    head = _commit(
        repo,
        {
            "src/lib.js": "export function used(x) {\n  return x + 1;\n}\n\n"
            "function helper() {\n  return 2;\n}\n"
        },
    )
    result = _score(repo, base, head, "scope")
    assert _messages(result, "dead") == ["new helper is not used anywhere"]


def test_reusability_clone_in_javascript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    body = (
        "  let total = 0;\n  let count = 0;\n  for (const item of items) {\n"
        "    if (item.price > 0 && item.quantity > 0) {\n"
        "      total += item.price * item.quantity;\n      count += item.quantity;\n"
        "    } else if (item.price < 0) {\n      total -= item.refund ?? 0;\n    }\n  }\n"
        "  const average = count > 0 ? total / count : 0;\n"
        "  return Math.round(average * 100) / 100 + total;\n"
    )
    base = _commit(repo, {"src/a.js": f"export function sumA(items) {{\n{body}}}\n"})
    head = _commit(repo, {"src/b.js": f"export function sumB(items) {{\n{body}}}\n"})
    result = _score(repo, base, head, "reusability")
    assert any("duplicates code at src/a.js" in m for m in _messages(result, "clones"))
    assert any("sumB re-implements src/a.js::sumA" in m for m in _messages(result, "reimplemented"))


def test_javascript_and_typescript_share_one_namespace(tmp_path: Path) -> None:
    """A TypeScript file that calls a JavaScript function uses it: removing it is a break."""
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "src/lib.js": "export function add(a, b) { return a + b }\n"
            "export function scale(x) { return x }\n",
            "src/main.ts": "import { add } from './lib';\nexport const three = add(1, 2);\n",
        },
    )
    head = _commit(repo, {"src/lib.js": "export function scale(x, factor) { return x * factor }\n"})
    result = _score(repo, base, head, "breaks")
    assert result.gate == "block"
    assert sorted(i.signal for i in result.items) == ["removed_used", "signature_unused"]


def test_risk_units_per_function_in_javascript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    source = "import { Worker } from 'worker_threads';\nfunction a() { return %d }\n"
    source += "function b() { return 2 }\nexport { a, b, Worker };\n"
    base = _commit(repo, {"src/m.js": source % 1})
    head = _commit(repo, {"src/m.js": source % 3})
    result = _score(repo, base, head, "risk")
    units = _messages(result, "unit")
    assert len(units) == 1 and units[0].startswith("a: ")
    change = next(s for s in result.signals if s.id == "change_type")
    assert change.raw == 1.0  # worker_threads


def test_structure_new_cycle_in_javascript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "src/x.js": "import { y } from './y';\nexport const x = () => y();\n",
            "src/y.js": "export const y = () => 1;\n",
        },
    )
    head = _commit(repo, {"src/y.js": "import { x } from './x';\nexport const y = () => x();\n"})
    result = _score(repo, base, head, "structure")
    cycles = [m.split(":")[0] for m in _messages(result, "cycles")]
    assert cycles == ["new typescript import cycle"]
    assert result.gate == "block"


def test_structure_cycle_between_javascript_and_typescript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "src/x.ts": "import { y } from './y';\nexport const x = (): number => y();\n",
            "src/y.js": "export const y = () => 1;\n",
        },
    )
    head = _commit(repo, {"src/y.js": "import { x } from './x';\nexport const y = () => x();\n"})
    result = _score(repo, base, head, "structure")
    assert [m.split(":")[0] for m in _messages(result, "cycles")] == ["new typescript import cycle"]


def test_maintainability_docs_in_javascript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/a.js": "export const a = 1;\n"})
    head = _commit(
        repo,
        {
            "src/a.js": "export const a = 1;\n/** Doubles. */\nexport function twice(x) "
            "{ return 2 * x; }\nexport function bare() {}\n",
        },
    )
    result = _score(repo, base, head, "maintainability")
    assert _messages(result, "docs") == ["new public bare has no doc comment"]


def _js_pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "package.json": '{"dependencies": {"left-pad": "1"}}\n',
            "src/lib.js": "export function used(x) {\n  return x + 1;\n}\n",
            "src/main.mjs": "import { used } from './lib';\nused(1);\n",
            "src/lib.test.js": "import { used } from './lib';\n"
            "it('adds', () => { expect(used(1)).toBe(2); });\n",
        },
    )
    head = _commit(
        repo,
        {
            "package.json": '{"dependencies": {"left-pad": "1", "lodash": "4"}}\n',
            "src/lib.js": "export function used(x) {\n  if (x > 1) {\n    return x + 2;\n  }\n"
            "  return x + 1;\n}\n\nexport function extra(y) {\n  return y * 2;\n}\n",
            "src/View.jsx": "export function View({ items }) {\n"
            "  return <ul>{items.map((i) => <li key={i}>{i}</li>)}</ul>;\n}\n",
        },
    )
    return repo, base, head


def _measured(card: Scorecard) -> set[str]:
    measured = set()
    for dim in QUALITY:
        result = card.dimension(dim)
        assert result is not None
        if result.items or result.score is not None:
            measured.add(dim)
    return measured


def test_a_javascript_pr_is_measured_in_every_quality_dimension(tmp_path: Path) -> None:
    repo, base, head = _js_pr(tmp_path)
    card = scorecard.score(repo, base, head, only=list(QUALITY))
    assert _measured(card) == set(QUALITY)


def test_a_javascript_pr_scores_the_same_three_times(tmp_path: Path) -> None:
    repo, base, head = _js_pr(tmp_path)
    cards = [scorecard.score(repo, base, head, only=list(QUALITY)) for _ in range(3)]
    assert len({c.fingerprint for c in cards}) == 1
    assert len({c.model_dump_json() for c in cards}) == 1
