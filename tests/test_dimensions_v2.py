"""The quality dimensions for Go, Rust, TypeScript and C++ (spec v2)."""

from pathlib import Path

from forge import scorecard
from forge.dimensions import DimensionResult
from tests.test_compliance import _commit as _commit_msg
from tests.test_compliance import _repo

GO_MOD = "module example.com/m\n\ngo 1.22\n"


def _commit(repo: Path, files: dict[str, str | None], message: str = "change") -> str:
    return _commit_msg(repo, files, message)


def _score(repo: Path, base: str, head: str, dim: str) -> DimensionResult:
    card = scorecard.score(repo, base, head, only=[dim])
    result = card.dimension(dim)
    assert result is not None
    return result


def _messages(result: DimensionResult, signal: str) -> list[str]:
    return [i.message for i in result.items if i.signal == signal]


def test_complexity_growth_in_go(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    simple = "package m\n\nfunc F(x int) int {\n\treturn x\n}\n"
    nested = (
        "package m\n\nfunc F(x int) int {\n\tfor i := 0; i < x; i++ {\n"
        "\t\tif i > 2 {\n\t\t\tif i%2 == 0 {\n\t\t\t\treturn i\n\t\t\t}\n\t\t}\n\t}\n"
        "\treturn x\n}\n"
    )
    base = _commit(repo, {"go.mod": GO_MOD, "m.go": simple})
    head = _commit(repo, {"m.go": nested})
    result = _score(repo, base, head, "complexity")
    assert result.spec_version == 2
    assert any("F: complexity 0 → 6" in m for m in _messages(result, "growth"))
    assert result.score is not None and result.score > 0


def test_readability_naming_per_language(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"README.md": "x\n"})
    head = _commit(
        repo,
        {
            "go.mod": GO_MOD,
            "a.go": "package m\n\nfunc do_thing() {}\n\nfunc DoThing() {}\n",
            "src/lib.rs": "pub fn DoThing() {}\n\npub fn do_thing() {}\n",
            "src/x.ts": "export function do_Thing(): void {}\nexport function doThing(): void {}\n",
            "src/App.tsx": "export function App(): null { return null; }\n",
            "src/m.cpp": "void Any_Style() {}\n",
        },
    )
    naming = _messages(_score(repo, base, head, "readability"), "naming")
    flagged = sorted(m.split(":")[0] for m in naming)
    assert flagged == ["DoThing", "do_Thing", "do_thing"]  # App (tsx) and C++ are fine


def test_scope_formatting_only_and_dead_code_in_rust(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    lib = "pub fn used(x: i32) -> i32 {\n    x + 1\n}\n"
    base = _commit(repo, {"Cargo.toml": "[package]\nname = 'm'\n", "src/lib.rs": lib,
                          "src/main.rs": "fn main() { m::used(1); }\n"})  # fmt: skip
    reformatted = "pub fn used(x: i32) -> i32 { x + 1 }\n\nfn helper() -> i32 {\n    2\n}\n"
    head = _commit(repo, {"src/lib.rs": reformatted})
    result = _score(repo, base, head, "scope")
    fluff = _messages(result, "fluff")
    assert any("used: " in m and "behavior unchanged" in m for m in fluff)
    assert _messages(result, "dead") == ["new helper is not used anywhere"]


def test_reusability_clone_and_shared_api_in_typescript(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    body = (
        "  let total = 0;\n  let count = 0;\n  for (const item of items) {\n"
        "    if (item.price > 0 && item.quantity > 0) {\n"
        "      total += item.price * item.quantity;\n      count += item.quantity;\n"
        "    } else if (item.price < 0) {\n      total -= item.refund ?? 0;\n    }\n  }\n"
        "  const average = count > 0 ? total / count : 0;\n"
        "  return Math.round(average * 100) / 100 + total;\n"
    )
    base = _commit(
        repo, {"src/a.ts": f"export function sumA(items: Item[]): number {{\n{body}}}\n"}
    )
    head = _commit(
        repo, {"src/b.ts": f"export function sumB(items: Item[]): number {{\n{body}}}\n"}
    )
    result = _score(repo, base, head, "reusability")
    assert any("duplicates code at src/a.ts" in m for m in _messages(result, "clones"))
    assert any("sumB re-implements src/a.ts::sumA" in m for m in _messages(result, "reimplemented"))
    assert _messages(result, "shared_api") == ["new public sumB has no doc comment and test"]


def test_breaks_removed_go_function_with_callers(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "go.mod": GO_MOD,
            "lib/lib.go": "package lib\n\nfunc Add(a, b int) int { return a + b }\n\n"
            "func Scale(x int) int { return x }\n",
            "cmd/main.go": 'package main\n\nimport "example.com/m/lib"\n\n'
            "func main() { lib.Add(1, 2) }\n",
        },
    )
    head = _commit(repo, {"lib/lib.go": "package lib\n\nfunc Scale(x, factor int) int "
                                       "{ return x * factor }\n"})  # fmt: skip
    result = _score(repo, base, head, "breaks")
    assert result.gate == "block"
    kinds = sorted(i.signal for i in result.items)
    assert kinds == ["removed_used", "signature_unused"]


def test_risk_units_per_function_with_concurrency(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/m.cpp": "#include <mutex>\nint a() { return 1; }\nint b() "
                                     "{ return 2; }\n"})  # fmt: skip
    head = _commit(repo, {"src/m.cpp": "#include <mutex>\nint a() { return 3; }\nint b() "
                                     "{ return 2; }\n"})  # fmt: skip
    result = _score(repo, base, head, "risk")
    units = _messages(result, "unit")
    assert len(units) == 1 and units[0].startswith("a: ")
    change = next(s for s in result.signals if s.id == "change_type")
    assert change.raw == 1.0  # <mutex>


def test_structure_new_cycles_in_each_language(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {
            "go.mod": GO_MOD,
            "a/a.go": 'package a\n\nimport "example.com/m/b"\n\nfunc A() { b.B() }\n',
            "b/b.go": "package b\n\nfunc B() {}\n",
            "src/x.ts": "import { y } from './y';\nexport const x = () => y();\n",
            "src/y.ts": "export const y = () => 1;\n",
            "inc/p.h": '#pragma once\n#include "q.h"\n',
            "inc/q.h": "#pragma once\n",
            "Cargo.toml": "[package]\nname = 'm'\n",
            "src/lib.rs": "mod c;\nmod d;\n",
            "src/c.rs": "use crate::d::D;\npub fn c() {}\n",
            "src/d.rs": "pub struct D;\n",
        },
    )
    head = _commit(
        repo,
        {
            "b/b.go": 'package b\n\nimport "example.com/m/a"\n\nfunc B() { a.A() }\n',
            "src/y.ts": "import { x } from './x';\nexport const y = () => x();\n",
            "inc/q.h": '#pragma once\n#include "p.h"\n',
            "src/d.rs": "use crate::c::c;\npub struct D;\n",
        },
    )
    result = _score(repo, base, head, "structure")
    cycles = sorted(m.split(":")[0] for m in _messages(result, "cycles"))
    assert cycles == [
        "new cpp import cycle",
        "new go import cycle",
        "new rust import cycle",
        "new typescript import cycle",
    ]
    assert result.gate == "block"


def test_maintainability_dependencies_and_docs(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"package.json": '{"dependencies": {"left-pad": "1"}}\n',
                          "src/a.ts": "export const a = 1;\n"})  # fmt: skip
    head = _commit(
        repo,
        {
            "package.json": '{"dependencies": {"left-pad": "1", "lodash": "4"}}\n',
            "Cargo.toml": "[package]\nname = 'm'\n\n[dependencies]\nserde = '1'\n",
            "src/a.ts": "export const a = 1;\n/** Doubles. */\nexport function twice(x: number)"
            ": number { return 2 * x; }\nexport function bare(): void {}\n",
        },
    )
    result = _score(repo, base, head, "maintainability")
    deps = _messages(result, "dependencies")
    assert deps == ["new dependency cargo:serde", "new dependency npm:lodash"]
    assert _messages(result, "docs") == ["new public bare has no doc comment"]
