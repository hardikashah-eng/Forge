"""Syntax errors from the code model's parser, used when a compiler can't run.

The tree-sitter wheel isn't needed: a stand-in parser hands back a small node tree shaped
like tree-sitter's (type, is_missing, start_point, children).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from forge import codemodel
from forge.runners import common


@dataclass
class _Node:
    type: str
    row: int = 0
    is_missing: bool = False
    children: list[_Node] = field(default_factory=list)

    @property
    def start_point(self) -> tuple[int, int]:
        return (self.row, 0)


@dataclass
class _Tree:
    root_node: _Node


class _Parser:
    def __init__(self, root: _Node) -> None:
        self.root = root

    def parse(self, _src: bytes) -> _Tree:
        return _Tree(self.root)


def _use_tree(monkeypatch: pytest.MonkeyPatch, root: _Node) -> None:
    def fake_parser(_grammar: Any) -> Any:
        return _Parser(root)

    monkeypatch.setattr(codemodel, "_parser", fake_parser)


def _write(tmp_path: Path, text: str) -> str:
    (tmp_path / "lib.rs").write_text(text, encoding="utf-8", newline="")
    return "lib.rs"


def test_reports_the_first_error_in_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path
    path = _write(root, "fn a() {\n    let x = ;\n}\nfn b() {\n    let y = ;\n}\n")
    tree = _Node(
        "source_file",
        children=[
            _Node("function_item", 0, children=[_Node("ERROR", 1)]),
            _Node("function_item", 3, children=[_Node("ERROR", 4)]),
        ],
    )
    _use_tree(monkeypatch, tree)

    found = common.syntax_findings(root, [path])

    assert [(f.line, f.snippet) for f in found] == [(2, "let x = ;")]


def test_an_error_before_a_later_sibling_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path
    path = _write(root, "fn a() {\n    oops(\n}\nfn b() {}\n")
    tree = _Node(
        "source_file",
        children=[
            _Node("function_item", 0, children=[_Node("ERROR", 1)]),
            _Node("function_item", 3, children=[_Node("}", 3, is_missing=True)]),
        ],
    )
    _use_tree(monkeypatch, tree)

    found = common.syntax_findings(root, [path])

    assert [f.line for f in found] == [2]


@pytest.mark.parametrize("breaker", ["\f", "\v", "\x1c", "\x85", "\u2028", "\u2029"])
def test_snippet_counts_lines_the_way_tree_sitter_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, breaker: str
) -> None:
    # tree-sitter starts a new row only at "\n"; str.splitlines() also splits at these.
    # ("\r" never reaches the parser: read_text turns lone "\r" and "\r\n" into "\n".)
    root = tmp_path
    path = _write(root, f"// a{breaker}b\nfn ok() {{}}\nlet broken = ;\n")
    _use_tree(monkeypatch, _Node("source_file", children=[_Node("ERROR", 2)]))

    found = common.syntax_findings(root, [path])

    assert [(f.line, f.snippet) for f in found] == [(3, "let broken = ;")]


def test_crlf_lines_keep_their_snippet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path
    path = _write(root, "fn ok() {}\r\nlet broken = ;\r\n")
    _use_tree(monkeypatch, _Node("source_file", children=[_Node("ERROR", 1)]))

    found = common.syntax_findings(root, [path])

    assert [(f.line, f.snippet) for f in found] == [(2, "let broken = ;")]


def test_error_on_a_row_past_the_text_has_an_empty_snippet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path
    path = _write(root, "fn a() {")
    _use_tree(monkeypatch, _Node("source_file", children=[_Node("}", 5, is_missing=True)]))

    found = common.syntax_findings(root, [path])

    assert [(f.line, f.snippet) for f in found] == [(6, "")]


def test_a_clean_tree_reports_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path
    path = _write(root, "fn ok() {}\n")
    _use_tree(monkeypatch, _Node("source_file", children=[_Node("function_item")]))

    assert common.syntax_findings(root, [path]) == []
