"""Risk's ``change_type``: TypeScript's ``node:`` imports name the same built-in modules."""

from __future__ import annotations

from fractions import Fraction
from typing import Any, cast

import pytest

from forge.codemodel import Module
from forge.dimensions import _langs
from forge.dimensions.risk import Risk, imports_marker

TS_MARKERS = ["worker_threads", "cluster"]


@pytest.mark.parametrize(
    ("imported", "marker"),
    [
        ("node:worker_threads", "worker_threads"),
        ("node:cluster", "cluster"),
        ("worker_threads", "worker_threads"),  # the bare name, as before
    ],
)
def test_typescript_node_scheme_matches_marker(imported: str, marker: str) -> None:
    assert imports_marker("typescript", imported, marker)


@pytest.mark.parametrize(
    ("language", "imported", "marker", "expected"),
    [
        ("typescript", "node:fs", "worker_threads", False),
        ("typescript", "node:worker_threads_extra", "worker_threads", False),
        ("typescript", "./node:worker_threads", "worker_threads", False),
        ("go", "sync/atomic", "sync", True),
        ("go", "syncthing/lib", "sync", False),
        ("rust", "std::sync::Mutex", "std::sync", True),
        ("rust", "node:worker_threads", "worker_threads", False),  # only TypeScript has it
        ("cpp", "<thread>", "<thread>", True),
        ("cpp", "<threads.h>", "<thread>", False),
    ],
)
def test_other_imports_match_as_before(
    language: str, imported: str, marker: str, expected: bool
) -> None:
    assert imports_marker(language, imported, marker) is expected


def _change_type(monkeypatch: pytest.MonkeyPatch, imports: set[str]) -> float:
    """``change_type`` of the file-level unit for a TypeScript file with these imports."""
    module = Module(language="typescript", path="src/w.ts", imports=imports)
    monkeypatch.setattr(_langs, "module", lambda ctx, which, path: module)
    units = Risk()._other_units(
        cast(Any, None), "src/w.ts", Fraction(1), {"bugfix": 0.0, "churn": 0.0}, 0.0,
        {1}, set(), ({}, {}), {"typescript": TS_MARKERS},
    )  # fmt: skip
    assert len(units) == 1
    return units[0].raw["change_type"]


@pytest.mark.parametrize("imported", ["node:worker_threads", "node:cluster"])
def test_node_scheme_concurrency_import_is_a_concurrency_change(
    monkeypatch: pytest.MonkeyPatch, imported: str
) -> None:
    assert _change_type(monkeypatch, {imported}) == 1.0


def test_bare_concurrency_import_still_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _change_type(monkeypatch, {"worker_threads"}) == 1.0


def test_other_node_builtin_is_not_a_concurrency_change(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _change_type(monkeypatch, {"node:fs", "node:path"}) == 0.0
