"""Readability: function length, nesting, naming and explained complexity. See the spec."""

from __future__ import annotations

import io
import json
import tokenize
from pathlib import Path

from forge import pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, combine, signal
from forge.runners.python import _tool
from forge.spec import Spec


def _has_comment(source: str, start: int, end: int) -> bool:
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        return any(tok.type == tokenize.COMMENT and start <= tok.start[0] <= end for tok in tokens)
    except (tokenize.TokenError, SyntaxError):
        return False


class Readability(Dimension):
    id = "readability"
    title = "Readability"
    order = 60
    spec_file = "scoring/readability.v1.md"
    spec_sha256 = "0fb33ad34697f6d7c6d071281a3734c3f057f172cc6a94b82ba92198a8c8d4a0"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        threshold = int(spec.params["complex_threshold"])
        lengths: list[int] = []
        nestings: list[int] = []
        complex_total = complex_explained = 0
        changed_lines = 0
        files = ctx.changed_in("python")
        for path in files:
            source = ctx.read("head", path)
            tree = pyast.parse(source)
            added, _ = ctx.line_changes(path)
            changed_lines += len(added)
            if tree is None or source is None:
                result.incomplete.append(f"{path}: could not be parsed")
                continue
            for fn in pyast.functions(tree):
                if not fn.touches(added):
                    continue
                lengths.append(fn.length)
                depth = pyast.max_nesting(fn.node)
                nestings.append(depth)
                if fn.length > 120 or depth > 5:
                    result.items.append(
                        Item(signal="length" if fn.length > 120 else "nesting", path=path,
                             line=fn.start,
                             message=f"{fn.qualname}: {fn.length} lines, nesting {depth}")
                    )  # fmt: skip
                if pyast.cognitive_complexity(fn.node) >= threshold:
                    complex_total += 1
                    if fn.has_doc or _has_comment(source, fn.start, fn.end):
                        complex_explained += 1
                    else:
                        result.items.append(
                            Item(signal="explained", path=path, line=fn.start,
                                 message=f"{fn.qualname} is complex and unexplained")
                        )  # fmt: skip
        naming = self._naming(ctx, files, spec, result)
        signals = [
            signal(spec, "length", sum(lengths) / len(lengths) if lengths else None,
                   f"{len(lengths)} touched functions"),
            signal(spec, "nesting", sum(nestings) / len(nestings) if nestings else None),
            signal(spec, "naming", naming * 100 / changed_lines if changed_lines else None,
                   f"{naming} findings in {changed_lines} changed lines"),
            signal(spec, "explained",
                   complex_explained / complex_total if complex_total else None,
                   f"{complex_explained} of {complex_total} complex functions"),
        ]  # fmt: skip
        result.signals = signals
        result.score, _ = combine(signals, result.direction)
        result.items.sort(key=lambda i: (i.path, i.line))
        return result

    def _naming(self, ctx: Context, files: list[str], spec: Spec, result: DimensionResult) -> int:
        if not files:
            return 0
        rules = ",".join(spec.params["naming_rules"])
        proc = _tool(
            "ruff", "check", "--isolated", "--no-cache", "--exit-zero",
            "--output-format", "json", "--select", rules, "--", *files,
            cwd=ctx.head_tree,
        )  # fmt: skip
        try:
            findings = json.loads(proc.stdout or "[]")
        except json.JSONDecodeError:
            result.incomplete.append("naming check could not run")
            return 0
        count = 0
        for item in findings:
            path = Path(item["filename"]).resolve().relative_to(ctx.head_tree.resolve()).as_posix()
            line = int(item["location"]["row"])
            if line in ctx.line_changes(path)[0]:
                count += 1
                result.items.append(
                    Item(signal="naming", path=path, line=line,
                         message=f"{item['code']}: {item['message']}")
                )  # fmt: skip
        return count
