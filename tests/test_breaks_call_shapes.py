"""Breaks (Python): signature changes that break existing calls without removing a name.

A parameter that loses its default, becomes keyword-only or positional-only, or a removed
``*args``/``**kwargs``, breaks callers just as a removed parameter does.
"""

from pathlib import Path

import pytest

from forge import scorecard
from forge.dimensions import DimensionResult
from tests.test_compliance import _commit, _repo

LIB = "def parse(text, strict=False, *args, **options):\n    return len(text)\n"
USER = "from pkg.lib import parse\n\nX = parse('a', True)\n"


def _breaks(tmp_path: Path, new_lib: str, lib: str = LIB, user: str = USER) -> DimensionResult:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {
        "src/pkg/__init__.py": "",
        "src/pkg/lib.py": lib,
        "src/pkg/app.py": user,
    }
    base = _commit(repo, files, "base")
    head = _commit(repo, {"src/pkg/lib.py": new_lib}, "head")
    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")
    assert d is not None
    return d


@pytest.mark.parametrize(
    ("signature", "note"),
    [
        ("text, strict, *args, **options", "parameter strict is now required"),
        ("text, *args, strict=False, **options", "parameter strict is now keyword-only"),
        ("text, /, strict=False, *args, **options", "parameter text is now positional-only"),
        ("text, strict=False, *args", "removed parameter **options"),
        ("text, strict=False, **options", "removed parameter *args"),
    ],
)
def test_call_breaking_change_with_callers_blocks(
    tmp_path: Path, signature: str, note: str
) -> None:
    d = _breaks(tmp_path, f"def parse({signature}):\n    return len(text)\n")

    assert d.gate == "block"
    assert d.extra["count"] == 1
    assert d.score == 25  # signature_used: 25 points x (0.5 + default criticality 0.5)
    assert [i.message for i in d.items] == [f"parse: {note} (used in src/pkg/app.py)"]


@pytest.mark.parametrize(
    "signature",
    [
        "text, strict=False, *args, mode=1, **options",  # a new optional keyword
        "text, strict=False, *rest, **kw",  # the catch-alls renamed: calls still match
        "text=None, strict=False, *args, **options",  # a new default loosens the call
    ],
)
def test_compatible_change_is_not_a_break(tmp_path: Path, signature: str) -> None:
    d = _breaks(tmp_path, f"def parse({signature}):\n    return len(text or '')\n")

    assert d.gate == "pass"
    assert d.extra.get("count", 0) == 0
    assert d.items == []


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("self, n=1", "self, /, n=1"),  # self was never passed by keyword
        ("self, *, n=1", "self, n=1"),  # keyword-only to positional-or-keyword loosens
    ],
)
def test_method_changes_that_keep_calls_working(tmp_path: Path, before: str, after: str) -> None:
    lib = "class Job:\n    def run(self, n=1):\n        return n\n"
    lib = lib.replace("self, n=1", before)
    user = "from pkg.lib import Job\n\nX = Job().run(n=2)\n"

    d = _breaks(tmp_path, lib.replace(before, after), lib=lib, user=user)

    assert d.gate == "pass"
    assert d.items == []
