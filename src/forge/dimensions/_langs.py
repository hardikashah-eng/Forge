"""Shared helpers for scoring Go, Rust, TypeScript (and JavaScript) and C++ through the
code model.

Python keeps its own, unchanged path in every dimension (its v1 results don't move); these
helpers give the other four languages the same measurements from ``forge.codemodel``.
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
from pathlib import Path

from forge import codemodel, globs
from forge.codemodel import Function, Module
from forge.context import Context

OTHER = ("go", "rust", "typescript", "cpp")
# Third-party and generated code is never the PR author's work.
_SKIP_DIRS = {".git", "node_modules", "vendor", "third_party", "target", "build", "dist",
              "out", ".venv", "__pycache__"}  # fmt: skip


# Built and minified JavaScript is generated, not written: it's never scored.
_GENERATED_JS = (".min.js", ".min.mjs", ".min.cjs", ".bundle.js", ".chunk.js")
# A JavaScript file is a test where Jest and Vitest look for one by default, in the
# folders the TypeScript standards name for tests, or by a test glob written for JavaScript.
_JS_TESTS = (
    "**/*.test.js", "**/*.spec.js", "**/*.test.mjs", "**/*.spec.mjs",
    "**/*.test.cjs", "**/*.spec.cjs", "**/*.test.jsx", "**/*.spec.jsx", "**/__tests__/**",
)  # fmt: skip


def language(path: str) -> str | None:
    """The code-model language of a path, if it is one of the non-Python languages
    (JavaScript is read as TypeScript)."""
    if path.endswith(_GENERATED_JS):
        return None
    lang = codemodel.language_of(path)
    lang = "typescript" if lang == "javascript" else lang
    return lang if lang in OTHER else None


def strip_js(path: str) -> str:
    """A JavaScript path without its extension, so ``./b`` names ``b.js`` as it does ``b.ts``."""
    suffix = next((s for s in codemodel.JS_SUFFIXES if path.endswith(s)), "")
    return path.removesuffix(suffix) if suffix else path


def is_test_file(ctx: Context, path: str) -> bool:
    """A test file by the language's standards (for Rust: files under ``tests/``, since its
    unit tests live inline and are recognised function by function instead)."""
    lang = language(path) or codemodel.language_of(path)
    std = ctx.standards.get(lang or "")
    if codemodel.is_javascript(path):
        trusted = std.tests.trusted_paths() if std is not None else []
        return globs.match_any(path, [*_JS_TESTS, *trusted])
    if std is None:
        return False
    return globs.match_any(path, std.tests.trusted_paths())


def changed(ctx: Context, include_deleted: bool = False, tests: bool = False) -> list[str]:
    """Changed non-Python code files (production files unless ``tests``)."""
    paths = ctx.changed + (ctx.deleted if include_deleted else [])
    return sorted(
        p for p in dict.fromkeys(paths)
        if language(p) and is_test_file(ctx, p) == tests and not _skipped(p)
    )  # fmt: skip


def _skipped(path: str) -> bool:
    return any(part in _SKIP_DIRS for part in path.split("/")[:-1])


@lru_cache(maxsize=8192)
def _parse(path: str, text: str) -> Module | None:
    return codemodel.parse(path, text)


def module(ctx: Context, which: str, path: str) -> Module | None:
    """The parsed file at ``base`` or ``head``, or None if it's missing or can't be parsed."""
    text = ctx.read(which, path)
    return None if text is None else _parse(path, text)


def files(tree: Path, lang: str | None = None) -> list[str]:
    """Every non-Python code file in an exported tree (one language, or all four)."""
    out = []
    for file in sorted(tree.rglob("*")):
        rel = file.relative_to(tree).as_posix()
        if not file.is_file() or _skipped(rel):
            continue
        found = language(rel)
        if found and (lang is None or found == lang):
            out.append(rel)
    return out


def tree_module(tree: Path, rel: str) -> Module | None:
    try:
        return _parse(rel, (tree / rel).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


def new_public(base: Module | None, head: Module) -> dict[str, Function]:
    """Public functions at the head that aren't tests and have no counterpart at the base
    (``codemodel.match_public``: a new function, or a new C++ overload)."""
    api = head.public()
    kept = set(codemodel.match_public(base.public() if base else {}, api).values())
    return {k: f for k, f in api.items() if f not in kept and not head.in_test(f)}


def production_functions(mod: Module) -> list[Function]:
    """Functions that aren't themselves tests (Rust ``#[test]`` and test modules)."""
    return [f for f in mod.functions if not mod.in_test(f)]


def references(ctx: Context, tree: Path, skip: set[str] | None = None
               ) -> tuple[dict[str, dict[str, set[str]]], dict[str, set[str]]]:  # fmt: skip
    """Per language: name -> files that use it; and the names used by tests.

    Test names come from test files and, for Rust, from inline test modules too.
    """
    refs: dict[str, dict[str, set[str]]] = {lang: {} for lang in OTHER}
    test_names: dict[str, set[str]] = {lang: set() for lang in OTHER}
    for rel in files(tree):
        if skip and rel in skip:
            continue
        mod = tree_module(tree, rel)
        lang = language(rel)
        if mod is None or lang is None:
            continue
        if is_test_file(ctx, rel) or mod.tests:
            test_names[lang] |= mod.names
        for name in mod.names:
            refs[lang].setdefault(name, set()).add(rel)
    return refs, test_names


def changed_prototypes(base: Module, head: Module | None) -> list[tuple[Function, Function | None]]:
    """C++ prototypes in a base header that the head doesn't keep as they were, each with
    its counterpart at the head, or None when it's gone.

    A prototype is kept when the head header declares or defines a public function with the
    same name and parameters. What's left of one name pairs only when exactly one head
    function of that name is left over (its parameters changed, or it became an inline
    definition with other parameters); otherwise it has no counterpart. Prototypes of a
    function the base header also defines are left to the definitions' check."""
    defined = {f.qualname for f in base.functions if f.is_public}
    old = [f for f in base.declarations if f.qualname not in defined]
    heads = [f for f in (head.declarations + head.functions if head else []) if f.is_public]
    kept = {(f.qualname, f.params) for f in heads}
    left = [f for f in old if (f.qualname, f.params) not in kept]
    taken = {(f.qualname, f.params) for f in old}
    spare: dict[str, list[Function]] = {}
    for f in heads:
        if (f.qualname, f.params) not in taken:
            spare.setdefault(f.qualname, []).append(f)
    names = Counter(f.qualname for f in left)
    pairs: list[tuple[Function, Function | None]] = []
    for f in left:
        single = names[f.qualname] == 1 and len(spare.get(f.qualname, [])) == 1
        pairs.append((f, spare[f.qualname][0] if single else None))
    return pairs


def lost_and_required(old: Function, new: Function) -> tuple[list[str], list[str]]:
    """Parameters of ``old`` that ``new`` lacks, and required parameters of ``new`` that
    ``old`` didn't have. Counted as multisets: an unnamed prototype parameter stands for its
    type, so in ``f(int, int)`` becoming ``f(int)`` one ``int`` is lost."""
    lost = Counter(old.params) - Counter(new.params)
    required = Counter(new.required) - Counter(old.params)
    return list(lost.elements()), list(required.elements())
