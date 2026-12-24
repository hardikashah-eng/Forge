"""Readability: function length, nesting, naming and explained complexity. See the spec."""

from __future__ import annotations

import io
import json
import re
import subprocess
import tokenize
from pathlib import Path
from typing import Any

from forge import codemodel, pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, _langs, combine, signal
from forge.runners.python import _tool
from forge.spec import Spec

# Files where a PascalCase function is a component (or, in JavaScript, a constructor).
_COMPONENTS = (".tsx", *codemodel.JS_SUFFIXES)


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
    spec_file = "scoring/readability.v2.md"
    spec_sha256 = "df608b04150fb23e6f9959b8f2530ede4546daface0dfedd0380262a62f2280a"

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
        naming, naming_lines = self._naming(ctx, files, spec, result, changed_lines)
        for path in _langs.changed(ctx, tests=True) + _langs.changed(ctx):
            source = ctx.read("head", path)
            mod = _langs.module(ctx, "head", path)
            added, _ = ctx.line_changes(path)
            changed_lines += len(added)
            if mod is None or source is None:
                result.incomplete.append(f"{path}: could not be parsed")
                continue
            comments = codemodel.comment_lines(path, source)
            conventions = spec.params.get("naming", {}).get(mod.language)
            if conventions:
                naming_lines += len(added)
                naming += self._convention_findings(path, mod, added, conventions, result)
            for func in _langs.production_functions(mod):
                if not func.touches(added):
                    continue
                lengths.append(func.length)
                nestings.append(func.nesting)
                if func.length > 120 or func.nesting > 5:
                    result.items.append(
                        Item(signal="length" if func.length > 120 else "nesting", path=path,
                             line=func.start,
                             message=f"{func.qualname}: {func.length} lines, "
                             f"nesting {func.nesting}")
                    )  # fmt: skip
                if func.complexity >= threshold:
                    complex_total += 1
                    if func.has_doc or any(func.start <= n <= func.end for n in comments):
                        complex_explained += 1
                    else:
                        result.items.append(
                            Item(signal="explained", path=path, line=func.start,
                                 message=f"{func.qualname} is complex and unexplained")
                        )  # fmt: skip
        signals = [
            signal(spec, "length", sum(lengths) / len(lengths) if lengths else None,
                   f"{len(lengths)} touched functions"),
            signal(spec, "nesting", sum(nestings) / len(nestings) if nestings else None),
            signal(spec, "naming", naming * 100 / naming_lines if naming_lines else None,
                   f"{naming} findings in {naming_lines} changed lines"),
            signal(spec, "explained",
                   complex_explained / complex_total if complex_total else None,
                   f"{complex_explained} of {complex_total} complex functions"),
        ]  # fmt: skip
        result.signals = signals
        result.score, _ = combine(signals, result.direction)
        result.items.sort(key=lambda i: (i.path, i.line))
        return result

    def _convention_findings(
        self, path: str, mod: codemodel.Module, added: set[int], conventions: dict[str, str],
        result: DimensionResult,
    ) -> int:  # fmt: skip
        """New or changed names that break the language's naming convention."""
        count = 0
        function_rule = conventions.get("function")
        allowed_function = conventions.get("function_alt") if path.endswith(_COMPONENTS) else None
        for fn in mod.functions:
            if fn.start not in added or not function_rule:
                continue
            if mod.in_test(fn) or re.fullmatch(function_rule, fn.name):
                continue
            if allowed_function and re.fullmatch(allowed_function, fn.name):
                continue
            count += 1
            result.items.append(
                Item(signal="naming", path=path, line=fn.start,
                     message=f"{fn.qualname}: function names should match {function_rule}")
            )  # fmt: skip
        return count

    def _naming(
        self, ctx: Context, files: list[str], spec: Spec, result: DimensionResult, lines: int
    ) -> tuple[int, int]:
        """Naming findings on changed Python lines, and the changed lines they count against.

        When ruff gives no verdict, Python's lines don't count: (0, 0), never a clean pass.
        """
        if not files:
            return 0, lines
        selected = tuple(str(rule) for rule in spec.params["naming_rules"])
        proc = _tool(
            "ruff", "check", "--isolated", "--no-cache", "--exit-zero",
            "--output-format", "json", "--select", ",".join(selected), "--", *files,
            cwd=ctx.head_tree,
        )  # fmt: skip
        findings = _ruff_verdict(proc, result)
        if findings is None:
            return 0, 0
        count = 0
        for item in _selected_findings(findings, selected):
            path = Path(item["filename"]).resolve().relative_to(ctx.head_tree.resolve()).as_posix()
            line = int(item["location"]["row"])
            if line in ctx.line_changes(path)[0]:
                count += 1
                result.items.append(
                    Item(signal="naming", path=path, line=line,
                         message=f"{item['code']}: {item['message']}")
                )  # fmt: skip
        return count, lines


def _ruff_verdict(
    proc: subprocess.CompletedProcess[str], result: DimensionResult
) -> list[dict[str, Any]] | None:
    """ruff's findings, or None (noted as incomplete) when it gave no verdict.

    With ``--exit-zero`` ruff exits 0 whenever it checked the files, findings or not; any
    other exit (ruff missing, a crash) or output that isn't a list of findings is no verdict.
    """
    try:
        findings = json.loads(proc.stdout or "[]") if proc.returncode == 0 else None
    except json.JSONDecodeError:
        findings = None
    if isinstance(findings, list):
        return findings
    why = (proc.stderr or "").strip().splitlines()
    detail = f" (ruff exited {proc.returncode}: {why[-1]})" if why else ""
    result.incomplete.append(f"naming check could not run{detail}")
    return None


def _selected_findings(
    findings: list[dict[str, Any]], selected: tuple[str, ...]
) -> list[dict[str, Any]]:
    """Findings of the selected rules only. ruff reports syntax errors whatever is selected
    (code ``invalid-syntax``); they aren't naming findings, and the file is already listed
    as not parsed."""
    return [f for f in findings if str(f.get("code") or "").startswith(selected)]
