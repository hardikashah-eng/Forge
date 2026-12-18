"""Structure: import cycles, layers, internals, coupling and file size. See the spec."""

from __future__ import annotations

from pathlib import Path

import yaml

from forge import pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, combine, signal
from forge.spec import Spec

Graph = dict[str, set[str]]


def _modules(ctx: Context, tree: Path) -> dict[str, str]:
    """Module name -> path for every non-test Python file in an exported tree."""
    found: dict[str, str] = {}
    for file in sorted(tree.rglob("*.py")):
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


def _graph(tree: Path, modules: dict[str, str]) -> Graph:
    graph: Graph = {}
    for module, rel in modules.items():
        parsed = pyast.parse((tree / rel).read_text(encoding="utf-8", errors="replace"))
        targets: set[str] = set()
        if parsed is not None:
            is_package = rel.endswith("__init__.py")
            for name in pyast.imports(parsed, module, is_package):
                target = _resolve(name, modules)
                if target is not None and target != module:
                    targets.add(target)
        # `from pkg import mod` names both pkg and pkg.mod: keep the most specific.
        graph[module] = {t for t in targets if not any(o.startswith(t + ".") for o in targets)}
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


def _component(module: str, depth: int) -> str:
    return ".".join(module.split(".")[:depth])


def _layer_of(module: str, layers: list[list[str]]) -> int | None:
    best: tuple[int, int] | None = None  # (prefix length, layer index)
    for position, layer in enumerate(layers):
        for prefix in layer:
            if module == prefix or module.startswith(prefix + "."):
                if best is None or len(prefix) > best[0]:
                    best = (len(prefix), position)
    return None if best is None else best[1]


class Structure(Dimension):
    id = "structure"
    title = "Structure"
    order = 70
    spec_file = "scoring/structure.v1.md"
    spec_sha256 = "e8b59cdf4cc6ba77131a31a3e994b527a27fdb86a62d094f529d703e330643a1"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        changed = [p for p in ctx.changed_in("python") if not ctx.is_test(p)]
        if not changed:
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

        sizes = [
            len((ctx.head_tree / p).read_text(encoding="utf-8", errors="replace").splitlines())
            for p in changed
        ]
        signals = [
            signal(spec, "cycles", float(len(new_cycles))),
            signal(spec, "layers", float(layer_breaks),
                   "" if layers else "no layers declared in .forge/layers.yaml"),
            signal(spec, "internals", float(internals)),
            signal(spec, "coupling", float(coupling), f"{len(new_edges)} new import edges"),
            signal(spec, "file_size", float(max(sizes))),
        ]  # fmt: skip
        result.signals = signals
        result.score, _ = combine(signals, result.direction)
        if new_cycles and spec.params.get("block_on_new_cycle", True):
            result.gate = "block"
            result.reasons.append(f"{len(new_cycles)} new import cycle(s)")
        return result

    def _layers(self, ctx: Context) -> list[list[str]]:
        path = ctx.policy_tree / ".forge" / "layers.yaml"
        if not path.is_file():
            return []
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return [list(layer) for layer in data.get("layers", [])]
