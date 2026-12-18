"""Complexity: cognitive complexity of the functions a PR touches. See the locked spec."""

from __future__ import annotations

from forge import pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, combine, signal
from forge.spec import Spec


class Complexity(Dimension):
    id = "complexity"
    title = "Complexity"
    order = 50
    spec_file = "scoring/complexity.v1.md"
    spec_sha256 = "82cb82b83530e7a688e54f3e1278f9e80241b5ea230ff1b12ea1d7b475be1be0"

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
            base_fns = {f.qualname: f for f in pyast.functions(base_tree)} if base_tree else {}
            added, _ = ctx.line_changes(path)
            for fn in pyast.functions(head_tree):
                if not fn.touches(added):
                    continue
                after = pyast.cognitive_complexity(fn.node)
                peak = after if peak is None else max(peak, after)
                old = base_fns.get(fn.qualname)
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
