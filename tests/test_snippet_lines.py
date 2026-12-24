"""Finding snippets come from the line the checker reported, counted the way it counts lines.

``str.splitlines`` also splits at form feeds and other separators that Python, Go, Rust
and C/C++ checkers don't count as line ends, so every finding below one got the snippet of
a line above it. The snippet is part of ``Finding.key()``, so that also changed which
findings a PR introduced.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from forge import standards
from forge.findings import Finding, split_new
from forge.runners import read_line
from forge.runners.python import PythonRunner

FF = "\x0c"  # form feed: Python and C source often separates sections with one


def _write(root: Path, name: str, text: str) -> str:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_bytes(text.encode("utf-8"))
    return name


def test_form_feed_doesnt_shift_the_snippet(tmp_path: Path) -> None:
    path = _write(tmp_path, "a.py", f"import os\n{FF}\nimport sys\nx = 1\n")
    # ruff, mypy and the tokenizer call `import sys` line 3
    assert read_line(tmp_path, path, 3) == "import sys"
    assert read_line(tmp_path, path, 4) == "x = 1"


@pytest.mark.parametrize(
    "separator",
    ["\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"],
    ids=["vt", "ff", "fs", "gs", "rs", "nel", "ls", "ps"],
)
@pytest.mark.parametrize("name", ["m.py", "m.go", "m.rs", "m.cc"])
def test_only_newlines_end_lines_outside_javascript(
    tmp_path: Path, separator: str, name: str
) -> None:
    path = _write(tmp_path, name, f"first = 'a{separator}b'\nsecond\n")
    assert read_line(tmp_path, path, 1) == f"first = 'a{separator}b'"
    assert read_line(tmp_path, path, 2) == "second"


@pytest.mark.parametrize("name", ["m.ts", "m.tsx", "m.js", "m.mjs", "M.TS"])
@pytest.mark.parametrize("separator", ["\u2028", "\u2029"])
def test_javascript_line_separators_still_end_lines(
    tmp_path: Path, name: str, separator: str
) -> None:
    # ESLint and tsc count U+2028 and U+2029 as line terminators
    path = _write(tmp_path, name, f"// a{separator}const b = 1;\nconst c = 2;\n")
    assert read_line(tmp_path, path, 2) == "const b = 1;"
    assert read_line(tmp_path, path, 3) == "const c = 2;"


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
def test_newlines_of_every_style_still_count(tmp_path: Path, newline: str) -> None:
    path = _write(tmp_path, "m.py", newline.join(["a = 1", "b = 2", "c = 3", ""]))
    assert [read_line(tmp_path, path, n) for n in (1, 2, 3)] == ["a = 1", "b = 2", "c = 3"]
    assert read_line(tmp_path, path, 4) == ""
    assert read_line(tmp_path, path, 0) == ""


def _finding(root: Path, path: str, line: int) -> Finding:
    return Finding(kind="lint", tool="ruff", code="F401", path=path, line=line,
                   message="`sys` imported but unused",
                   snippet=read_line(root, path, line))  # fmt: skip


def test_editing_the_line_above_an_old_finding_doesnt_make_it_new(tmp_path: Path) -> None:
    base, head = tmp_path / "base", tmp_path / "head"
    before = f"import os\n{FF}\n# helpers\nimport sys\n"
    after = f"import os\n{FF}\n# helpers for the CLI\nimport sys\n"
    path = _write(base, "a.py", before)
    _write(head, "a.py", after)
    # the PR edited only the comment; `import sys` was unused before and still is
    new, existing = split_new([_finding(base, path, 4)], [_finding(head, path, 4)])
    assert new == []
    assert [f.snippet for f in existing] == ["import sys"]


@pytest.mark.skipif(importlib.util.find_spec("ruff") is None, reason="ruff isn't importable")
def test_ruff_finding_after_a_form_feed_has_its_own_line(tmp_path: Path) -> None:
    path = _write(tmp_path, "a.py", f"import os\n{FF}\nimport sys\n\nprint(os)\n")
    std = standards.load("python").standards
    std.checks = {"lint": std.checks["lint"].model_copy(update={"ignore": [], "select": ["F401"]})}
    result = PythonRunner().run(tmp_path, [path], std, tmp_path / "work")
    assert [(f.line, f.snippet) for f in result.findings] == [(3, "import sys")]
