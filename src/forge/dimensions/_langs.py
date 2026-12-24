"""Shared helpers for scoring Go, Rust, TypeScript and C++ through the code model.

Python keeps its own, unchanged path in every dimension (its v1 results don't move); these
helpers give the other four languages the same measurements from ``forge.codemodel``.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from forge import codemodel, globs
from forge.codemodel import Function, Module
from forge.context import Context

OTHER = ("go", "rust", "typescript", "cpp")
# Third-party and generated code is never the PR author's work.
_SKIP_DIRS = {".git", "node_modules", "vendor", "third_party", "target", "build", "dist",
              "out", ".venv", "__pycache__"}  # fmt: skip


def language(path: str) -> str | None:
    """The code-model language of a path, if it is one of the four non-Python languages."""
    lang = codemodel.language_of(path)
    return lang if lang in OTHER else None


def is_test_file(ctx: Context, path: str) -> bool:
    """A test file by the language's standards (for Rust: files under ``tests/``, since its
    unit tests live inline and are recognised function by function instead)."""
    lang = codemodel.language_of(path)
    std = ctx.standards.get(lang or "")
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
