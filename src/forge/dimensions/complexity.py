"""Complexity: cognitive complexity of the functions a PR touches. See the locked spec."""

from __future__ import annotations

from forge import pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, _langs, combine, signal
from forge.spec import Spec


class Complexity(Dimension):
    id = "complexity"
    title = "Complexity"
    order = 50
    spec_file = "scoring/complexity.v2.md"
    spec_sha256 = "82b839b37e69aeb23164d3e7300d09245e3d2136f04537eddb031d64ddf7e788"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        before_total = after_total = 0
        modified = 0
        peak: int | None = None
        for path in ctx.changed_in("python"):
            if ctx.is_test(path):
                continue
            head_tree = pyast.parse(ctx.read("head", path))
            if head_tree is None:
                result.incomplete.append(f"{path}: could not be parsed")
                continue
            base_tree = pyast.parse(ctx.read("base", path))
            # same-named functions (a property's setter, @overload stubs) are paired one to one
            base_fns = pyast.keyed(pyast.functions(base_tree)) if base_tree else {}
            added, _ = ctx.line_changes(path)
            for key, fn in pyast.keyed(pyast.functions(head_tree)).items():
                if not fn.touches(added):
                    continue
                after = pyast.cognitive_complexity(fn.node)
                peak = after if peak is None else max(peak, after)
                old = base_fns.get(key)
                if old is None:
                    result.items.append(
                        Item(signal="peak", path=path, line=fn.start,
                             message=f"new {fn.qualname}: complexity {after}")
                    )  # fmt: skip
                    continue
                before = pyast.cognitive_complexity(old.node)
                before_total += before
                after_total += after
                modified += 1
                if after != before:
                    result.items.append(
                        Item(signal="growth", path=path, line=fn.start,
                             message=f"{fn.qualname}: complexity {before} → {after}")
                    )  # fmt: skip
        for path in _langs.changed(ctx):  # Go, Rust, TypeScript, C++
            head_mod = _langs.module(ctx, "head", path)
            if head_mod is None:
                result.incomplete.append(f"{path}: could not be parsed")
                continue
            base_mod = _langs.module(ctx, "base", path)
            base_funcs = {f.qualname: f for f in base_mod.functions} if base_mod else {}
            added, _ = ctx.line_changes(path)
            for func in _langs.production_functions(head_mod):
                if not func.touches(added):
                    continue
                peak = func.complexity if peak is None else max(peak, func.complexity)
                prior = base_funcs.get(func.qualname)
                if prior is None:
                    result.items.append(
                        Item(signal="peak", path=path, line=func.start,
                             message=f"new {func.qualname}: complexity {func.complexity}")
                    )  # fmt: skip
                    continue
                before_total += prior.complexity
                after_total += func.complexity
                modified += 1
                if func.complexity != prior.complexity:
                    result.items.append(
                        Item(signal="growth", path=path, line=func.start,
                             message=f"{func.qualname}: complexity {prior.complexity} → "
                             f"{func.complexity}")
                    )  # fmt: skip
        growth = (after_total - before_total) / max(before_total, 1) if modified else None
        signals = [
            signal(spec, "growth", growth, f"{before_total} → {after_total} in {modified} fn"),
            signal(spec, "peak", None if peak is None else float(peak)),
        ]
        result.signals = signals
        result.score, partial = combine(signals, result.direction)
        if partial and result.score is not None:
            result.incomplete.append("only new functions touched; growth not measured")
        result.items.sort(key=lambda i: (i.path, i.line))
        return result
