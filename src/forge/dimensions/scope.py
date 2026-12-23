"""Scope: fluff, spread, size against history and dead additions. See the locked spec."""

from __future__ import annotations

import ast

from forge import codemodel, globs, pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, _langs, combine, signal
from forge.spec import Spec


def _same_tree(a: ast.AST | None, b: ast.AST | None) -> bool:
    return a is not None and b is not None and ast.dump(a) == ast.dump(b)


def _area(path: str) -> str:
    parts = path.split("/")[:-1]
    return "/".join(parts[:2]) if parts else "."


class Scope(Dimension):
    id = "scope"
    title = "Scope"
    order = 80
    spec_file = "scoring/scope.v2.md"
    spec_sha256 = "8b894318251cde8c2a09ebb15ba91e61996be48700cf82807ea776026a3cbd41"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        suffixes = tuple(spec.params["code_suffixes"])
        code = [p for p in ctx.changed + ctx.deleted if p.endswith(suffixes)]
        if not code:
            return result
        declared = self._declared_scope(ctx, spec)

        changed_lines = incidental = 0
        areas: set[str] = set()
        outside: set[str] = set()  # areas of non-test files outside the declared scope
        for path in code:
            added, removed = ctx.line_changes(path)
            lines = len(added) + len(removed)
            changed_lines += lines
            if not ctx.is_test(path):
                areas.add(_area(path))
            if declared and not globs.match_any(path, declared):
                if not ctx.is_test(path):
                    outside.add(_area(path))
                incidental += lines
                result.items.append(
                    Item(signal="fluff", path=path,
                         message=f"{lines} changed lines outside the declared scope")
                )  # fmt: skip
                continue
            if path.endswith(".py"):
                incidental += self._formatting_only(ctx, path, added, removed, result)
            elif _langs.language(path):
                incidental += self._same_tokens(ctx, path, added, removed, result)

        if declared:
            # An area counts when the PR touched a file there that the scope doesn't cover,
            # so a scope narrower than an area (src/pkg/auth/** in src/pkg) isn't spread.
            spread = len(outside)
        else:
            spread = max(0, len(areas) - 1)
        size = self._size_ratio(ctx, spec, changed_lines, suffixes)
        dead = self._dead_ratio(ctx, result)
        signals = [
            signal(spec, "fluff", incidental / changed_lines if changed_lines else None,
                   f"{incidental} of {changed_lines} changed lines"),
            signal(spec, "spread", float(spread),
                   ("declared scope: " + ", ".join(declared)) if declared
                   else "areas: " + ", ".join(sorted(areas))),
            signal(spec, "size", size[0], size[1]),
            signal(spec, "dead", dead[0], dead[1]),
        ]  # fmt: skip
        result.signals = signals
        result.score, _ = combine(signals, result.direction)
        result.items.sort(key=lambda i: (i.signal, i.path, i.line))
        return result

    def _declared_scope(self, ctx: Context, spec: Spec) -> list[str]:
        found = [
            glob.strip()
            for value in ctx.trailers(str(spec.params["scope_trailer"]))
            for glob in value.split(",")
            if glob.strip()
        ]
        return sorted(set(found))

    def _formatting_only(
        self, ctx: Context, path: str, added: set[int], removed: set[int], result: DimensionResult
    ) -> int:
        base = pyast.parse(ctx.read("base", path))
        head = pyast.parse(ctx.read("head", path))
        if base is None or head is None:
            return 0
        if _same_tree(base, head):
            result.items.append(
                Item(signal="fluff", path=path,
                     message="formatting or comments only: no change in behavior")
            )  # fmt: skip
            return len(added) + len(removed)
        base_fns = {f.qualname: f for f in pyast.functions(base)}
        count = 0
        for fn in pyast.functions(head):
            old = base_fns.get(fn.qualname)
            if old is None or not fn.touches(added) or not _same_tree(old.node, fn.node):
                continue
            lines = sum(1 for n in added if fn.start <= n <= fn.end)
            lines += sum(1 for n in removed if old.start <= n <= old.end)
            count += lines
            result.items.append(
                Item(signal="fluff", path=path, line=fn.start,
                     message=f"{fn.qualname}: {lines} lines reformatted, behavior unchanged")
            )  # fmt: skip
        return count

    def _same_tokens(
        self, ctx: Context, path: str, added: set[int], removed: set[int], result: DimensionResult
    ) -> int:
        """Go, Rust, TypeScript, C++: a change that leaves the code's tokens identical (only
        whitespace, comments or layout moved) changes no behavior."""
        base_text, head_text = ctx.read("base", path), ctx.read("head", path)
        if base_text is None or head_text is None:
            return 0

        def toks(text: str, lo: int = 0, hi: int = 1 << 30) -> list[str]:
            return [t for t, line in codemodel.tokens(path, text, False) if lo <= line <= hi]

        if toks(base_text) == toks(head_text):
            result.items.append(
                Item(signal="fluff", path=path,
                     message="formatting or comments only: no change in behavior")
            )  # fmt: skip
            return len(added) + len(removed)
        base_mod = _langs.module(ctx, "base", path)
        head_mod = _langs.module(ctx, "head", path)
        if base_mod is None or head_mod is None:
            return 0
        base_funcs = {f.qualname: f for f in base_mod.functions}
        count = 0
        for func in head_mod.functions:
            prior = base_funcs.get(func.qualname)
            if prior is None or not func.touches(added):
                continue
            if toks(head_text, func.start, func.end) != toks(base_text, prior.start, prior.end):
                continue
            lines = sum(1 for n in added if func.start <= n <= func.end)
            lines += sum(1 for n in removed if prior.start <= n <= prior.end)
            count += lines
            result.items.append(
                Item(signal="fluff", path=path, line=func.start,
                     message=f"{func.qualname}: {lines} lines reformatted, behavior unchanged")
            )  # fmt: skip
        return count

    def _size_ratio(
        self, ctx: Context, spec: Spec, changed_lines: int, suffixes: tuple[str, ...]
    ) -> tuple[float | None, str]:
        commits = ctx.git(
            "log", "--first-parent", "--format=%H", f"-n{spec.params['history_commits']}",
            f"{ctx.compare_sha}",
        ).split()  # fmt: skip
        sizes: list[int] = []
        for sha in commits:
            parents = ctx.git("rev-list", "--parents", "-n1", sha).split()
            if len(parents) < 2:
                continue
            total = 0
            for row in ctx.git("diff", "--numstat", parents[1], sha).splitlines():
                added, removed, name = row.split("\t", 2)
                if name.endswith(suffixes) and added != "-":
                    total += int(added) + int(removed)
            if total:
                sizes.append(total)
        if len(sizes) < int(spec.params["history_minimum"]):
            return None, f"only {len(sizes)} earlier code commits; not enough history"
        sizes.sort()
        rank = max(0, -(-len(sizes) * int(spec.params["size_percentile"]) // 100) - 1)
        typical = sizes[rank]
        return changed_lines / typical, f"{changed_lines} lines vs typical {typical}"

    def _dead_ratio(self, ctx: Context, result: DimensionResult) -> tuple[float | None, str]:
        new_fns: list[tuple[str, pyast.FunctionInfo]] = []
        for path in ctx.changed_in("python"):
            if ctx.is_test(path):
                continue
            head = pyast.parse(ctx.read("head", path))
            if head is None:
                continue
            base = pyast.parse(ctx.read("base", path))
            old = {f.qualname for f in pyast.functions(base)} if base else set()
            for fn in pyast.functions(head):
                if fn.qualname in old or fn.node.decorator_list:
                    continue
                if fn.name.startswith("__") and fn.name.endswith("__"):
                    continue
                new_fns.append((path, fn))
        other = self._new_functions_other(ctx)
        if not new_fns and not other:
            return None, "no new functions"
        references: dict[str, int] = {}
        for file in sorted(ctx.head_tree.rglob("*.py")):
            tree = pyast.parse(file.read_text(encoding="utf-8", errors="replace"))
            if tree is None:
                continue
            for node in ast.walk(tree):
                name: str | None = None
                if isinstance(node, ast.Name):
                    name = node.id
                elif isinstance(node, ast.Attribute):
                    name = node.attr
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    name = node.value  # names in __all__, registries, getattr
                if name:
                    references[name] = references.get(name, 0) + 1
        dead = 0
        for path, fn in new_fns:
            if references.get(fn.name, 0) == 0:
                dead += 1
                result.items.append(
                    Item(signal="dead", path=path, line=fn.start,
                         message=f"new {fn.qualname} is not used anywhere")
                )  # fmt: skip
        if other:
            refs, _ = _langs.references(ctx, ctx.head_tree)
            for path, lang, func in other:
                own = refs[lang].get(func.name, set())
                if not own - {path} and not self._used_in_own_file(ctx, path, func):
                    dead += 1
                    result.items.append(
                        Item(signal="dead", path=path, line=func.start,
                             message=f"new {func.qualname} is not used anywhere")
                    )  # fmt: skip
        total = len(new_fns) + len(other)
        return dead / total, f"{dead} of {total} new functions unused"

    def _new_functions_other(self, ctx: Context) -> list[tuple[str, str, codemodel.Function]]:
        """New functions in Go, Rust, TypeScript and C++ files, minus entry points and
        functions a framework calls by convention."""
        entry = {"main", "init", "new", "default", "drop", "fmt", "constructor", "render"}
        out = []
        for path in _langs.changed(ctx):
            head = _langs.module(ctx, "head", path)
            lang = _langs.language(path)
            if head is None or lang is None:
                continue
            base = _langs.module(ctx, "base", path)
            old = {f.qualname for f in base.functions} if base else set()
            for func in _langs.production_functions(head):
                if func.qualname in old or func.decorated or func.name.lower() in entry:
                    continue
                if func.name.startswith(("Test", "Benchmark", "Example", "Fuzz")) and (
                    lang == "go"
                ):
                    continue
                out.append((path, lang, func))
        return out

    def _used_in_own_file(self, ctx: Context, path: str, func: codemodel.Function) -> bool:
        """Called somewhere in its own file, outside its own body."""
        text = ctx.read("head", path) or ""
        return any(
            name == func.name and not func.start <= line <= func.end
            for name, line in codemodel.tokens(path, text, False)
        )
