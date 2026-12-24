"""Structure: import cycles, layers, internals, coupling and file size. See the spec."""

from __future__ import annotations

import ast
from pathlib import Path

import yaml

from forge import pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, _langs, combine, signal
from forge.spec import Spec

Graph = dict[str, set[str]]


def _modules(ctx: Context, tree: Path) -> dict[str, str]:
    """Module name -> path for every non-test Python file in an exported tree."""
    found: dict[str, str] = {}
    for file in pyast.python_files(tree):
        rel = file.relative_to(tree).as_posix()
        if ctx.is_test(rel):
            continue
        found[pyast.module_name(rel)] = rel
    return found


def _resolve(name: str, modules: dict[str, str]) -> str | None:
    parts = name.split(".")
    while parts:
        candidate = ".".join(parts)
        if candidate in modules:
            return candidate
        parts.pop()
    return None


def _one_name_imports(parsed: ast.Module) -> list[ast.Module]:
    """Each name an import statement brings in, as its own one-import module."""
    statements: list[ast.stmt] = []
    for node in ast.walk(parsed):
        if isinstance(node, ast.Import):
            statements += [ast.Import(names=[alias]) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            statements += [
                ast.ImportFrom(module=node.module, names=[alias], level=node.level)
                for alias in node.names
            ]
    return [ast.Module(body=[statement], type_ignores=[]) for statement in statements]


def _targets(
    parsed: ast.Module, module: str, is_package: bool, modules: dict[str, str]
) -> set[str]:
    """The modules one file imports: each imported name is an edge to the longest module
    it refers to. ``from pkg import mod`` names both pkg and pkg.mod, so it is an edge to
    pkg.mod alone; ``from pkg import helper`` (defined in pkg) is an edge to pkg, also when
    the same statement or file imports a submodule of pkg too."""
    targets: set[str] = set()
    for single in _one_name_imports(parsed):
        found = {
            target
            for name in pyast.imports(single, module, is_package)
            if (target := _resolve(name, modules)) is not None and target != module
        }
        targets |= {t for t in found if not any(o.startswith(t + ".") for o in found)}
    return targets


def _graph(tree: Path, modules: dict[str, str]) -> Graph:
    graph: Graph = {}
    for module, rel in modules.items():
        parsed = pyast.parse((tree / rel).read_text(encoding="utf-8", errors="replace"))
        is_package = rel.endswith("__init__.py")
        graph[module] = set() if parsed is None else _targets(parsed, module, is_package, modules)
    return graph


def _cycles(graph: Graph) -> list[frozenset[str]]:
    """Strongly connected components with two or more modules (Tarjan, iterative)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    result: list[frozenset[str]] = []
    counter = 0
    for root in sorted(graph):
        if root in index:
            continue
        work: list[tuple[str, list[str]]] = [(root, sorted(graph.get(root, ())))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            if children:
                child = children.pop(0)
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, sorted(graph.get(child, ()))))
                elif child in on_stack:
                    low[node] = min(low[node], index[child])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                members: set[str] = set()
                while True:
                    top = stack.pop()
                    on_stack.discard(top)
                    members.add(top)
                    if top == node:
                        break
                if len(members) > 1:
                    result.append(frozenset(members))
    return result


def _component(module: str, depth: int, sep: str = ".") -> str:
    return sep.join(module.split(sep)[:depth])


def _layer_of(module: str, layers: list[list[str]], sep: str = ".") -> int | None:
    best: tuple[int, int] | None = None  # (prefix length, layer index)
    for position, layer in enumerate(layers):
        for prefix in layer:
            if module == prefix or module.startswith(prefix + sep):
                if best is None or len(prefix) > best[0]:
                    best = (len(prefix), position)
    return None if best is None else best[1]


_TS_EXTS = (".ts", ".tsx", ".mts", ".cts", "/index.ts", "/index.tsx")
# A declaration file's extension is ``.d.ts`` (``.d.mts``, ``.d.cts``), not ``.ts``: TypeScript
# resolves ``./types`` to ``types.d.ts``, so its node is ``types``. Longest suffix first.
_EXT = (".d.ts", ".d.mts", ".d.cts", ".tsx", ".ts", ".mts", ".cts", ".rs", ".go")


def _strip(path: str) -> str:
    for ext in _EXT:
        if path.endswith(ext):
            return path[: -len(ext)]
    return path


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else "."


def _rust_node(tree: Path, rel: str) -> str:
    """``crate/src/a/b.rs`` and ``crate/src/a/b/mod.rs`` -> ``crate/src/a/b``;
    ``crate/src/lib.rs`` -> ``crate/src``."""
    name = rel.rsplit("/", 1)[-1]
    if name in ("lib.rs", "main.rs", "mod.rs"):
        return _parent(rel)
    return _strip(rel)


def _crate_src(tree: Path, rel: str) -> str | None:
    directory = _parent(rel)
    while True:
        if (tree / directory / "Cargo.toml").is_file() or directory == ".":
            return "src" if directory == "." else f"{directory}/src"
        if "/" not in directory:
            return "src" if (tree / "Cargo.toml").is_file() else None
        directory = _parent(directory)


def _node_of(tree: Path, rel: str, lang: str) -> str:
    if lang == "go":
        return _parent(rel)
    if lang == "rust":
        return _rust_node(tree, rel)
    if lang == "typescript":
        return _strip(_langs.strip_js(rel)).removesuffix("/index")
    return rel


def _go_modules(tree: Path) -> list[tuple[str, str]]:
    """(module path, directory) for every go.mod, longest module path first."""
    found = []
    for gomod in tree.rglob("go.mod"):
        if not gomod.is_file():  # a directory or dangling link named go.mod isn't a module
            continue
        for line in gomod.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("module "):
                directory = gomod.parent.relative_to(tree).as_posix()
                found.append((line.split()[1], directory))
                break
    return sorted(found, key=lambda m: -len(m[0]))


# TypeScript resolves a relative import written with the JavaScript extension it compiles to
# (``moduleResolution`` node16 and nodenext require it, bundler allows it) to the source file:
# ``./a.js`` -> ``a.ts``/``a.tsx``, ``./a.jsx`` -> ``a.tsx``, ``./a.mjs`` -> ``a.mts``,
# ``./a.cjs`` -> ``a.cts``.
_JS_EXTS = (".jsx", ".mjs", ".cjs", ".js")


def _ts_target(rel: str, imp: str) -> str | None:
    """The graph node a TypeScript relative import names, or ``None`` for a package import.

    Written the way TypeScript resolves it: with or without an extension (``.ts`` or the
    ``.js`` it compiles to), and ``dir``, ``dir/index`` and ``dir/index.js`` all name the
    folder's ``index`` file, which ``_node_of`` folds into the folder."""
    if not imp.startswith("."):
        return None
    joined = Path(_parent(rel), imp).as_posix()
    parts: list[str] = []
    for part in joined.split("/"):
        if part == "..":
            if parts:
                parts.pop()
        elif part not in (".", ""):
            parts.append(part)
    target = "/".join(parts)
    js = next((ext for ext in _JS_EXTS if target.endswith(ext)), None)
    target = target.removesuffix(js) if js else _strip(target)
    return target.removesuffix("/index")


def _resolve_other(tree: Path, rel: str, imp: str, lang: str, nodes: set[str],
                   go_mods: list[tuple[str, str]]) -> str | None:  # fmt: skip
    if lang == "go":
        for module, directory in go_mods:
            if imp == module or imp.startswith(module + "/"):
                tail = imp[len(module) :].strip("/")
                target = "/".join(p for p in (directory, tail) if p and p != ".") or "."
                return target if target in nodes else None
        return None
    if lang == "rust":
        here = _rust_node(tree, rel)
        segments = imp.split("::")
        if segments[0] == "crate":
            src = _crate_src(tree, rel)
            if src is None:
                return None
            base, rest = src, segments[1:]
        elif segments[0] in ("super", "self"):
            base, rest = here, segments
            while rest and rest[0] in ("super", "self"):
                base = _parent(base) if rest[0] == "super" else base
                rest = rest[1:]
        else:
            return None
        for cut in range(len(rest), -1, -1):
            candidate = "/".join([base, *rest[:cut]])
            if candidate in nodes and candidate != here:
                return candidate
        return None
    if lang == "typescript":
        node = _ts_target(rel, imp)
        return node if node in nodes else None
    # C++: quoted includes, relative to the file, then the repo's usual include roots
    if imp.startswith("<"):
        return None
    for root in (_parent(rel), ".", "include", "src"):
        candidate = Path(root, imp).as_posix().removeprefix("./")
        if candidate in nodes:
            return candidate
    return None


def _path_graph(ctx: Context, tree: Path, lang: str) -> tuple[Graph, dict[str, str]]:
    """The import graph of one language's non-test files, and a file for each node."""
    files = [rel for rel in _langs.files(tree, lang) if not _langs.is_test_file(ctx, rel)]
    owner: dict[str, str] = {}
    for rel in files:
        owner.setdefault(_node_of(tree, rel, lang), rel)
    nodes = set(owner)
    go_mods = _go_modules(tree) if lang == "go" else []
    graph: Graph = {node: set() for node in nodes}
    for rel in files:
        mod = _langs.tree_module(tree, rel)
        if mod is None:
            continue
        source = _node_of(tree, rel, lang)
        for imp in mod.imports:
            target = _resolve_other(tree, rel, imp, lang, nodes, go_mods)
            if target is not None and target != source:
                graph[source].add(target)
    return graph, owner


class Structure(Dimension):
    id = "structure"
    title = "Structure"
    order = 70
    spec_file = "scoring/structure.v2.md"
    spec_sha256 = "30a44669def8858422e5eccf971be5895c7dda17f37e6392b595b815b5e4d896"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        changed = [p for p in ctx.changed_in("python") if not ctx.is_test(p)]
        other = _langs.changed(ctx)
        if not changed and not other:
            return result
        depth = int(spec.params["component_depth"])
        markers = set(spec.params["internal_markers"])

        base_modules = _modules(ctx, ctx.base_tree)
        head_modules = _modules(ctx, ctx.head_tree)
        base_graph = _graph(ctx.base_tree, base_modules)
        head_graph = _graph(ctx.head_tree, head_modules)
        old_edges = {(a, b) for a, targets in base_graph.items() for b in targets}
        changed_modules = {pyast.module_name(p) for p in changed}
        new_edges = sorted(
            (a, b)
            for a, targets in head_graph.items()
            for b in targets
            if (a, b) not in old_edges and a in changed_modules
        )

        old_cycles = _cycles(base_graph)
        new_cycles = [c for c in _cycles(head_graph) if not any(c <= old for old in old_cycles)]
        for cycle in new_cycles:
            members = sorted(cycle)
            result.items.append(
                Item(signal="cycles", path=head_modules[members[0]],
                     message="new import cycle: " + " → ".join(members))
            )  # fmt: skip

        layers = self._layers(ctx)
        layer_breaks = 0
        internals = 0
        coupling = 0
        for a, b in new_edges:
            path = head_modules[a]
            if _component(a, depth) != _component(b, depth):
                coupling += 1
                result.items.append(
                    Item(signal="coupling", path=path, message=f"new dependency {a} → {b}")
                )
                parts = b.split(".")
                if any(p in markers or (p.startswith("_") and p != "__init__") for p in parts):
                    internals += 1
                    result.items.append(
                        Item(signal="internals", path=path,
                             message=f"{a} reaches into internals of {b}")
                    )  # fmt: skip
            if layers:
                la, lb = _layer_of(a, layers), _layer_of(b, layers)
                if la is not None and lb is not None and lb < la:
                    layer_breaks += 1
                    result.items.append(
                        Item(signal="layers", path=path,
                             message=f"{a} (layer {la + 1}) imports upward from {b} "
                                     f"(layer {lb + 1})")
                    )  # fmt: skip

        other_counts = self._other_languages(ctx, other, depth, markers, layers, result)
        new_cycles_total = len(new_cycles) + other_counts["cycles"]
        layer_breaks += other_counts["layers"]
        internals += other_counts["internals"]
        coupling += other_counts["coupling"]
        new_edges_total = len(new_edges) + other_counts["edges"]
        sizes = [
            len((ctx.head_tree / p).read_text(encoding="utf-8", errors="replace").splitlines())
            for p in changed + other
            if (ctx.head_tree / p).is_file()
        ] or [0]
        signals = [
            signal(spec, "cycles", float(new_cycles_total)),
            signal(spec, "layers", float(layer_breaks),
                   "" if layers else "no layers declared in .forge/layers.yaml"),
            signal(spec, "internals", float(internals)),
            signal(spec, "coupling", float(coupling), f"{new_edges_total} new import edges"),
            signal(spec, "file_size", float(max(sizes))),
        ]  # fmt: skip
        result.signals = signals
        result.score, _ = combine(signals, result.direction)
        if new_cycles_total and spec.params.get("block_on_new_cycle", True):
            result.gate = "block"
            result.reasons.append(f"{new_cycles_total} new import cycle(s)")
        return result

    def _other_languages(
        self, ctx: Context, changed: list[str], depth: int, markers: set[str],
        layers: list[list[str]], result: DimensionResult,
    ) -> dict[str, int]:  # fmt: skip
        """The same checks for Go, Rust, TypeScript and C++, on each language's own import
        graph. Nodes are paths (a Go package's directory, a Rust module, a TypeScript or C++
        file without its extension), so components and layers are path prefixes."""
        counts = dict.fromkeys(("cycles", "layers", "internals", "coupling", "edges"), 0)
        for lang in sorted({lang for p in changed if (lang := _langs.language(p))}):
            base_graph, _ = _path_graph(ctx, ctx.base_tree, lang)
            head_graph, owner = _path_graph(ctx, ctx.head_tree, lang)
            touched = {_node_of(ctx.head_tree, p, lang) for p in changed
                       if _langs.language(p) == lang}  # fmt: skip
            old_edges = {(a, b) for a, targets in base_graph.items() for b in targets}
            new_edges = sorted((a, b) for a, targets in head_graph.items() for b in targets
                               if (a, b) not in old_edges and a in touched)  # fmt: skip
            counts["edges"] += len(new_edges)
            old_cycles = _cycles(base_graph)
            for cycle in _cycles(head_graph):
                if any(cycle <= old for old in old_cycles):
                    continue
                counts["cycles"] += 1
                members = sorted(cycle)
                result.items.append(
                    Item(signal="cycles", path=owner.get(members[0], members[0]),
                         message=f"new {lang} import cycle: " + " → ".join(members))
                )  # fmt: skip
            for a, b in new_edges:
                path = owner.get(a, a)
                if _component(a, depth, "/") != _component(b, depth, "/"):
                    counts["coupling"] += 1
                    result.items.append(
                        Item(signal="coupling", path=path, message=f"new dependency {a} → {b}")
                    )
                    if any(p in markers or p.startswith("_") for p in b.split("/")):
                        counts["internals"] += 1
                        result.items.append(
                            Item(signal="internals", path=path,
                                 message=f"{a} reaches into internals of {b}")
                        )  # fmt: skip
                la, lb = _layer_of(a, layers, "/"), _layer_of(b, layers, "/")
                if layers and la is not None and lb is not None and lb < la:
                    counts["layers"] += 1
                    result.items.append(
                        Item(signal="layers", path=path,
                             message=f"{a} (layer {la + 1}) imports upward from {b} "
                                     f"(layer {lb + 1})")
                    )  # fmt: skip
        return counts

    def _layers(self, ctx: Context) -> list[list[str]]:
        path = ctx.policy_tree / ".forge" / "layers.yaml"
        if not path.is_file():
            return []
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        # A layer written as a plain string (``- pkg.api``) is one prefix, not its letters.
        return [
            [layer] if isinstance(layer, str) else list(layer) for layer in data.get("layers", [])
        ]
