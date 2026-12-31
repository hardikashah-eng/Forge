"""Reusability: copied code, re-implemented functions and usable new API. See the spec."""

from __future__ import annotations

import ast
import difflib
import io
import keyword
import tokenize

from forge import codemodel, pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, _langs, combine, signal
from forge.spec import Spec

_SKIP = {
    tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
    tokenize.ENCODING, tokenize.ENDMARKER,
}  # fmt: skip
Token = tuple[str, int]  # (normalized text, line)


def _tokens(source: str, normalize_names: bool) -> list[Token]:
    out: list[Token] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type in _SKIP:
                continue
            text = tok.string
            if tok.type == tokenize.NUMBER:
                text = "0"
            elif tok.type == tokenize.STRING or tok.type in _fstring_types():
                text = "S"
            elif normalize_names and tok.type == tokenize.NAME and not keyword.iskeyword(text):
                text = "N"
            out.append((text, tok.start[0]))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return []
    return out


def _fstring_types() -> set[int]:
    return {getattr(tokenize, n) for n in ("FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END")
            if hasattr(tokenize, n)}  # fmt: skip


def _segment(source: str, fn: pyast.FunctionInfo) -> str:
    lines = source.splitlines()[fn.start - 1 : fn.end]
    return "\n".join(lines) + "\n"


def _merge_ratio(
    python: tuple[float | None, str], other: tuple[int, int], unit: str, empty: str
) -> tuple[float | None, str]:
    """Combine Python's (ratio, "a of b <unit>") with the other languages' (a, b) counts."""
    part, whole = other
    if python[0] is not None:
        words = python[1].split()
        part, whole = part + int(words[0]), whole + int(words[2])
    if not whole:
        return None, empty
    return part / whole, f"{part} of {whole} {unit}"


def _gone_python(ctx: Context) -> set[tuple[str, str]]:
    """(path, qualname) of base Python functions the PR deletes, moves or renames away.

    Such a function isn't code the PR could reuse: the head no longer has it, so a new
    function that matches it is the same code moved, not a re-implementation.
    """
    gone: set[tuple[str, str]] = set()
    for path in dict.fromkeys(ctx.changed + ctx.deleted):
        if not path.endswith(".py"):
            continue
        base = pyast.parse(ctx.read("base", path))
        head_text = ctx.read("head", path)
        head = pyast.parse(head_text)
        if base is None or (head is None and head_text is not None):
            continue  # unparseable head: keep comparing against every base function
        kept = {f.qualname for f in pyast.functions(head)} if head else set()
        gone |= {(path, f.qualname) for f in pyast.functions(base) if f.qualname not in kept}
    return gone


def _gone_other(ctx: Context) -> set[tuple[str, str]]:
    """The same for Go, Rust, TypeScript and C++ functions."""
    gone: set[tuple[str, str]] = set()
    for path in _langs.changed(ctx, include_deleted=True):
        base = _langs.module(ctx, "base", path)
        head = _langs.module(ctx, "head", path)
        if base is None or (head is None and ctx.read("head", path) is not None):
            continue
        kept = {f.qualname for f in head.functions} if head else set()
        gone |= {(path, f.qualname) for f in base.functions if f.qualname not in kept}
    return gone


class Reusability(Dimension):
    id = "reusability"
    title = "Reusability"
    order = 75
    spec_file = "scoring/reusability.v2.md"
    spec_sha256 = "ba0bb1a487db9668b21828553ff8d0d9362b88f56a6e368e32977f5c08487ca8"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        changed = [p for p in ctx.changed_in("python") if not ctx.is_test(p)]
        other = _langs.changed(ctx)
        if not changed and not other:
            return result
        window = int(spec.params["clone_window_tokens"])

        clones = self._clones(ctx, changed, window, result) if changed else (None, "")
        reimplemented, new_fns = (
            self._reimplemented(ctx, changed, spec, result) if changed else (0, 0)
        )
        shared = self._shared_api(ctx, changed, result) if changed else (None, "")
        if other:
            clones = _merge_ratio(clones, self._clones_other(ctx, other, window, result),
                                  "added lines", "no lines added")  # fmt: skip
            more, more_new = self._reimplemented_other(ctx, other, spec, result)
            reimplemented, new_fns = reimplemented + more, new_fns + more_new
            shared = _merge_ratio(shared, self._shared_api_other(ctx, other, result),
                                  "new public symbols", "no new public API")  # fmt: skip
        signals = [
            signal(spec, "clones", clones[0], clones[1]),
            signal(spec, "reimplemented", float(reimplemented),
                   f"{reimplemented} of {new_fns} new functions"),
            signal(spec, "shared_api", shared[0], shared[1]),
        ]  # fmt: skip
        result.signals = signals
        result.score, _ = combine(signals, result.direction)
        result.items.sort(key=lambda i: (i.signal, i.path, i.line))
        return result

    def _clones_other(
        self, ctx: Context, changed: list[str], window: int, result: DimensionResult
    ) -> tuple[int, int]:
        """Copied token windows in Go, Rust, TypeScript and C++ (within each language)."""
        index: dict[tuple[str, tuple[str, ...]], list[tuple[str, int]]] = {}
        files: dict[str, list[Token]] = {}
        for rel in _langs.files(ctx.head_tree):
            if _langs.is_test_file(ctx, rel):
                continue
            lang = _langs.language(rel) or ""
            text = (ctx.head_tree / rel).read_text(encoding="utf-8", errors="replace")
            toks = codemodel.tokens(rel, text, False)
            files[rel] = toks
            for i in range(len(toks) - window + 1):
                key = (lang, tuple(t for t, _ in toks[i : i + window]))
                index.setdefault(key, []).append((rel, i))
        added_total = cloned_total = 0
        for path in changed:
            lang = _langs.language(path) or ""
            added, _ = ctx.line_changes(path)
            added_total += len(added)
            toks = files.get(path, [])
            cloned: set[int] = set()
            for i in range(len(toks) - window + 1):
                span = toks[i : i + window]
                lines = {line for _, line in span} & added
                if not lines:
                    continue
                key = (lang, tuple(t for t, _ in span))
                others = [(p, j) for p, j in index.get(key, [])
                          if p != path or abs(j - i) >= window]  # fmt: skip
                if others:
                    cloned |= lines
                    if not any(it.path == path and it.signal == "clones" for it in result.items):
                        where = others[0]
                        result.items.append(
                            Item(signal="clones", path=path, line=min(lines),
                                 message=f"duplicates code at {where[0]}:"
                                 f"{files[where[0]][where[1]][1]}")
                        )  # fmt: skip
            cloned_total += len(cloned)
        return cloned_total, added_total

    def _reimplemented_other(
        self, ctx: Context, changed: list[str], spec: Spec, result: DimensionResult
    ) -> tuple[int, int]:
        """New functions that closely match an existing function in the same language."""
        min_tokens = int(spec.params["similar_min_tokens"])
        threshold = float(spec.params["similarity"])
        existing: list[tuple[str, str, str, list[str]]] = []
        for rel in _langs.files(ctx.base_tree):
            if _langs.is_test_file(ctx, rel):
                continue
            mod = _langs.tree_module(ctx.base_tree, rel)
            if mod is None:
                continue
            source = (ctx.base_tree / rel).read_text(encoding="utf-8", errors="replace")
            for func in _langs.production_functions(mod):
                toks = [t for t, _ in codemodel.function_tokens(rel, source, func, True)]
                if len(toks) >= min_tokens:
                    existing.append((mod.language, rel, func.qualname, toks))
        gone = _gone_other(ctx)
        existing = [e for e in existing if (e[1], e[2]) not in gone]
        count = new = 0
        for path in changed:
            head = _langs.module(ctx, "head", path)
            text = ctx.read("head", path)
            if head is None or text is None:
                continue
            base = _langs.module(ctx, "base", path)
            old = {f.qualname for f in base.functions} if base else set()
            for func in _langs.production_functions(head):
                if func.qualname in old:
                    continue
                new += 1
                toks = [t for t, _ in codemodel.function_tokens(path, text, func, True)]
                if len(toks) < min_tokens:
                    continue
                for lang, rel, qualname, other in existing:
                    if lang != head.language or not 0.7 * len(toks) <= len(other) <= 1.3 * len(
                        toks
                    ):
                        continue
                    matcher = difflib.SequenceMatcher(None, toks, other, autojunk=False)
                    if matcher.quick_ratio() >= threshold and matcher.ratio() >= threshold:
                        count += 1
                        result.items.append(
                            Item(signal="reimplemented", path=path, line=func.start,
                                 message=f"{func.qualname} re-implements {rel}::{qualname} "
                                         f"({matcher.ratio():.0%} similar)")
                        )  # fmt: skip
                        break
        return count, new

    def _shared_api_other(
        self, ctx: Context, changed: list[str], result: DimensionResult
    ) -> tuple[int, int]:
        """New public functions: documented and exercised by a test of the same language."""
        _, test_names = _langs.references(ctx, ctx.head_tree)
        good = total = 0
        for path in changed:
            head = _langs.module(ctx, "head", path)
            lang = _langs.language(path)
            if head is None or lang is None:
                continue
            base = _langs.module(ctx, "base", path)
            for name, func in _langs.new_public(base, head).items():
                total += 1
                tested = func.name in test_names[lang]
                if func.has_doc and tested:
                    good += 1
                    continue
                missing = " and ".join(w for w, ok in (("doc comment", func.has_doc),
                                                       ("test", tested)) if not ok)  # fmt: skip
                result.items.append(
                    Item(signal="shared_api", path=path, line=func.start,
                         message=f"new public {name} has no {missing}")
                )  # fmt: skip
        return good, total

    def _clones(
        self, ctx: Context, changed: list[str], window: int, result: DimensionResult
    ) -> tuple[float | None, str]:
        index: dict[tuple[str, ...], list[tuple[str, int]]] = {}
        files: dict[str, list[Token]] = {}
        for file in pyast.python_files(ctx.head_tree):
            rel = file.relative_to(ctx.head_tree).as_posix()
            if ctx.is_test(rel):
                continue
            toks = _tokens(file.read_text(encoding="utf-8", errors="replace"), False)
            files[rel] = toks
            for i in range(len(toks) - window + 1):
                key = tuple(t for t, _ in toks[i : i + window])
                index.setdefault(key, []).append((rel, i))
        added_total = 0
        cloned_total = 0
        for path in changed:
            added, _ = ctx.line_changes(path)
            added_total += len(added)
            toks = files.get(path, [])
            cloned: set[int] = set()
            for i in range(len(toks) - window + 1):
                span = toks[i : i + window]
                lines = {line for _, line in span} & added
                if not lines:
                    continue
                key = tuple(t for t, _ in span)
                # the first other occurrence is enough: listing them all is quadratic on
                # repetitive code (generated tables), which stalled real repositories
                where = next(
                    ((p, j) for p, j in index.get(key, ()) if p != path or abs(j - i) >= window),
                    None,
                )
                if where is not None:
                    cloned |= lines
                    if not any(it.path == path and it.signal == "clones" for it in result.items):
                        other_line = files[where[0]][where[1]][1]
                        result.items.append(
                            Item(signal="clones", path=path, line=min(lines),
                                 message=f"duplicates code at {where[0]}:{other_line}")
                        )  # fmt: skip
            cloned_total += len(cloned)
        if not added_total:
            return None, "no lines added"
        return cloned_total / added_total, f"{cloned_total} of {added_total} added lines"

    def _reimplemented(
        self, ctx: Context, changed: list[str], spec: Spec, result: DimensionResult
    ) -> tuple[int, int]:
        min_tokens = int(spec.params["similar_min_tokens"])
        threshold = float(spec.params["similarity"])
        existing: list[tuple[str, str, list[str]]] = []
        for file in pyast.python_files(ctx.base_tree):
            rel = file.relative_to(ctx.base_tree).as_posix()
            if ctx.is_test(rel):
                continue
            source = file.read_text(encoding="utf-8", errors="replace")
            tree = pyast.parse(source)
            for fn in pyast.functions(tree) if tree else []:
                toks = [t for t, _ in _tokens(_segment(source, fn), True)]
                if len(toks) >= min_tokens:
                    existing.append((rel, fn.qualname, toks))
        gone = _gone_python(ctx)
        existing = [e for e in existing if (e[0], e[1]) not in gone]
        count = new = 0
        for path in changed:
            head_source = ctx.read("head", path)
            tree = pyast.parse(head_source)
            if tree is None or head_source is None:
                continue
            base_tree = pyast.parse(ctx.read("base", path))
            old = {f.qualname for f in pyast.functions(base_tree)} if base_tree else set()
            for fn in pyast.functions(tree):
                if fn.qualname in old:
                    continue
                new += 1
                toks = [t for t, _ in _tokens(_segment(head_source, fn), True)]
                if len(toks) < min_tokens:
                    continue
                for rel, qualname, other in existing:
                    if not 0.7 * len(toks) <= len(other) <= 1.3 * len(toks):
                        continue
                    matcher = difflib.SequenceMatcher(None, toks, other, autojunk=False)
                    if matcher.quick_ratio() >= threshold and matcher.ratio() >= threshold:
                        count += 1
                        result.items.append(
                            Item(signal="reimplemented", path=path, line=fn.start,
                                 message=f"{fn.qualname} re-implements {rel}::{qualname} "
                                         f"({matcher.ratio():.0%} similar)")
                        )  # fmt: skip
                        break
        return count, new

    def _shared_api(
        self, ctx: Context, changed: list[str], result: DimensionResult
    ) -> tuple[float | None, str]:
        test_names: set[str] = set()
        for file in pyast.python_files(ctx.head_tree):
            rel = file.relative_to(ctx.head_tree).as_posix()
            if ctx.is_test(rel):
                tree = pyast.parse(file.read_text(encoding="utf-8", errors="replace"))
                if tree is not None:
                    test_names |= pyast.names_used(tree)
        new_public: list[tuple[str, str, ast.stmt]] = []
        for path in changed:
            head = pyast.parse(ctx.read("head", path))
            if head is None:
                continue
            base = pyast.parse(ctx.read("base", path))
            old = pyast.public_symbols(base) if base else {}
            for name, node in pyast.public_symbols(head).items():
                if "." not in name and name not in old:
                    new_public.append((path, name, node))
        if not new_public:
            return None, "no new public API"
        good = 0
        for path, name, node in new_public:
            documented = (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and ast.get_docstring(node) is not None
            )
            tested = name in test_names
            if documented and tested:
                good += 1
            else:
                missing = " and ".join(
                    w for w, ok in (("docstring", documented), ("test", tested)) if not ok
                )
                result.items.append(
                    Item(signal="shared_api", path=path, line=getattr(node, "lineno", 0),
                         message=f"new public {name} has no {missing}")
                )  # fmt: skip
        return good / len(new_public), f"{good} of {len(new_public)} new public symbols"
