"""Reusability `reimplemented`: code the PR moves or renames isn't a re-implementation.

A function only counts as re-implemented when the code it matches is still in the head
tree, where the PR could have reused it. A module move, a function moved to another file
or renamed in place leaves nothing behind to reuse.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from forge import scorecard
from forge.dimensions import DimensionResult, _langs, reusability
from tests.test_compliance import _commit, _repo
from tests.test_dim_reusability import COPY, ORIGINAL

HISTOGRAM = '''def histogram(values: list[int], width: int) -> list[str]:
    """Draw bars."""
    peak = max(values) if values else 1
    lines: list[str] = []
    for index, value in enumerate(values):
        size = round(value / peak * width)
        lines.append(f"{index:>3} " + "#" * size + (" ." if size == 0 else ""))
    return lines
'''
MODULE = ORIGINAL + "\n\n" + HISTOGRAM

TS_BODY = (
    "  let total = 0;\n  let count = 0;\n  for (const item of items) {\n"
    "    if (item.price > 0 && item.quantity > 0) {\n"
    "      total += item.price * item.quantity;\n      count += item.quantity;\n"
    "    } else if (item.price < 0) {\n      total -= item.refund ?? 0;\n    }\n  }\n"
    "  const average = count > 0 ? total / count : 0;\n"
    "  return Math.round(average * 100) / 100 + total;\n"
)
TS_MODULE = f"export function sumA(items: Item[]): number {{\n{TS_BODY}}}\n"


def _reusability(
    tmp_path: Path, before: dict[str, str | None], after: dict[str, str | None]
) -> DimensionResult:
    repo = _repo(tmp_path)
    base = _commit(repo, before, "base")
    head = _commit(repo, after, "head")
    result = scorecard.score(repo, base, head, only=["reusability"]).dimension("reusability")
    assert result is not None
    return result


def _raw(result: DimensionResult, signal: str) -> float | None:
    return next(s.raw for s in result.signals if s.id == signal)


def _reimplemented_items(result: DimensionResult) -> list[str]:
    return [i.message for i in result.items if i.signal == "reimplemented"]


def test_module_move_is_not_a_reimplementation(tmp_path: Path) -> None:
    result = _reusability(
        tmp_path,
        {"src/pkg/__init__.py": "", "src/pkg/stats.py": MODULE},
        {"src/pkg/stats.py": None, "src/pkg/tables.py": MODULE},
    )
    assert _raw(result, "reimplemented") == 0
    assert _reimplemented_items(result) == []
    # clones 0 → 45; no re-implementation → 35; moved functions have no test → 0 of 20
    assert result.score == 80
    assert result.gate == "pass"


def test_function_moved_to_another_file_is_not_a_reimplementation(tmp_path: Path) -> None:
    result = _reusability(
        tmp_path,
        {"src/pkg/__init__.py": "", "src/pkg/stats.py": ORIGINAL + "\n\nLIMIT = 1\n"},
        {"src/pkg/stats.py": "LIMIT = 1\n", "src/pkg/report.py": ORIGINAL},
    )
    assert _raw(result, "reimplemented") == 0
    assert _reimplemented_items(result) == []


def test_function_renamed_in_place_is_not_a_reimplementation(tmp_path: Path) -> None:
    renamed = ORIGINAL.replace("def summarize", "def column_totals")
    result = _reusability(
        tmp_path,
        {"src/pkg/__init__.py": "", "src/pkg/stats.py": ORIGINAL},
        {"src/pkg/stats.py": renamed},
    )
    assert _raw(result, "reimplemented") == 0


def test_copy_of_a_function_that_stays_is_still_caught(tmp_path: Path) -> None:
    # The original stays at the head (its file only gains a constant), so the copy could
    # have reused it.
    result = _reusability(
        tmp_path,
        {"src/pkg/__init__.py": "", "src/pkg/stats.py": ORIGINAL},
        {"src/pkg/stats.py": ORIGINAL + "\n\nLIMIT = 1\n", "src/pkg/report.py": COPY},
    )
    assert _raw(result, "reimplemented") == 1
    [message] = _reimplemented_items(result)
    assert message.startswith("tally re-implements src/pkg/stats.py::summarize ")


def test_move_next_to_a_real_copy_counts_only_the_copy(tmp_path: Path) -> None:
    # stats.py (histogram) moves to tables.py, and report.py adds a copy of summarize,
    # which keep.py still has at the head.
    result = _reusability(
        tmp_path,
        {"src/pkg/__init__.py": "", "src/pkg/stats.py": HISTOGRAM, "src/pkg/keep.py": ORIGINAL},
        {"src/pkg/stats.py": None, "src/pkg/tables.py": HISTOGRAM, "src/pkg/report.py": COPY},
    )
    assert _raw(result, "reimplemented") == 1
    [message] = _reimplemented_items(result)
    assert message.startswith("tally re-implements src/pkg/keep.py::summarize ")


def test_unparseable_head_keeps_its_base_functions(tmp_path: Path) -> None:
    # A head file that doesn't parse can't show which functions it lost: compare as before.
    result = _reusability(
        tmp_path,
        {"src/pkg/__init__.py": "", "src/pkg/stats.py": ORIGINAL},
        {"src/pkg/stats.py": ORIGINAL + "\ndef broken(:\n", "src/pkg/report.py": COPY},
    )
    assert _raw(result, "reimplemented") == 1


def test_typescript_module_move_is_not_a_reimplementation(tmp_path: Path) -> None:
    result = _reusability(
        tmp_path,
        {"src/a.ts": TS_MODULE},
        {"src/a.ts": None, "src/b.ts": TS_MODULE},
    )
    assert _raw(result, "reimplemented") == 0
    assert _reimplemented_items(result) == []


def test_typescript_copy_of_a_kept_function_is_still_caught(tmp_path: Path) -> None:
    copy = TS_MODULE.replace("sumA", "sumB")
    result = _reusability(tmp_path, {"src/a.ts": TS_MODULE}, {"src/b.ts": copy})
    [message] = _reimplemented_items(result)
    assert message.startswith("sumB re-implements src/a.ts::sumA ")


def test_gone_other_lists_functions_the_head_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    # Unit check of the Go/Rust/TypeScript/C++ side without the tree-sitter grammars.
    def mod(*names: str) -> Any:
        return SimpleNamespace(functions=[SimpleNamespace(qualname=n) for n in names])

    trees: dict[tuple[str, str], Any] = {
        ("base", "a.go"): mod("A", "B"),
        ("head", "a.go"): mod("A"),
        ("base", "moved.ts"): mod("sumA"),
        ("base", "broken.rs"): mod("r"),
        ("head", "broken.rs"): None,
        ("head", "new.cpp"): mod("n"),
    }
    texts = {("head", "a.go"): "x", ("head", "broken.rs"): "x", ("head", "new.cpp"): "x"}
    ctx = cast(Any, SimpleNamespace(read=lambda which, path: texts.get((which, path))))
    monkeypatch.setattr(
        _langs,
        "changed",
        lambda c, include_deleted=False: sorted({path for _, path in trees}),
    )
    monkeypatch.setattr(_langs, "module", lambda c, w, p: trees.get((w, p)))
    # B left a.go, moved.ts was deleted; broken.rs doesn't parse at the head, so nothing
    # is assumed gone from it; new.cpp has no base.
    assert reusability._gone_other(ctx) == {("a.go", "B"), ("moved.ts", "sumA")}
