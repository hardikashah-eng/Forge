"""Go methods on generic types belong to the type, not to its type parameter.

``func (s *Stack[T]) Push(v T)`` is ``Stack.Push``. The code model used to take the last
name in the receiver, ``T``, so every generic type's methods shared one scope per type
parameter name: renaming ``T`` read as a removed API, and ``Queue.Len`` hid behind
``Stack.Len``.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from forge import codemodel as cm
from forge import scorecard
from forge.dimensions import _langs
from tests.test_compliance import _commit, _repo

SRC = """package stack

func (s *Stack[T]) Push(v T) {}
func (s *Stack[T]) Len() {}
func (q *Queue[T]) Len() {}
func (p Pair[K, V]) Key() {}
func (Box[T]) Get() {}
func (c *Client) Do() {}
func (r Ring[ T ]) Next() {}
func New() {}
"""

QUALNAMES = {
    "Stack.Push",
    "Stack.Len",
    "Queue.Len",
    "Pair.Key",
    "Box.Get",
    "Client.Do",
    "Ring.Next",
    "New",
}


class _Node:
    """Just enough of tree_sitter.Node for the code model's Go walk."""

    def __init__(self, src: str, type_: str, start: int, end: int) -> None:
        self.type = type_
        self.start_byte = start
        self.end_byte = end
        self.is_named = True
        self.children: list[_Node] = []
        self.fields: dict[str, _Node] = {}
        self.parent: _Node | None = None
        self.start_point = (src.count("\n", 0, start), 0)
        self.end_point = (src.count("\n", 0, end), 0)

    def add(self, child: _Node, field: str | None = None) -> _Node:
        child.parent = self
        self.children.append(child)
        if field:
            self.fields[field] = child
        return child

    @property
    def named_children(self) -> list[_Node]:
        return list(self.children)

    @property
    def child_count(self) -> int:
        return len(self.children)

    @property
    def prev_named_sibling(self) -> _Node | None:
        if self.parent is None:
            return None
        siblings = self.parent.named_children
        at = siblings.index(self)
        return siblings[at - 1] if at else None

    def child_by_field_name(self, name: str) -> _Node | None:
        return self.fields.get(name)

    def children_by_field_name(self, name: str) -> list[_Node]:
        found = self.fields.get(name)
        return [found] if found is not None else []


_FUNC = re.compile(
    r"^func (?:(?P<recv>\([^)]*\)) )?(?P<name>\w+)\((?P<params>[^)]*)\)[^{\n]*\{[^\n]*\}$", re.M
)


def _tree(src: str) -> _Node:
    """Stand-in syntax tree: one declaration per ``func`` line, and an identifier leaf for
    every word (so the references index sees callers)."""
    root = _Node(src, "source_file", 0, len(src))
    for m in _FUNC.finditer(src):
        kind = "method_declaration" if m.group("recv") else "function_declaration"
        node = root.add(_Node(src, kind, m.start(), m.end()))
        node.add(_Node(src, "field_identifier", m.start("name"), m.end("name")), "name")
        if m.group("recv"):
            node.add(_Node(src, "parameter_list", m.start("recv"), m.end("recv")), "receiver")
        params = node.add(
            _Node(src, "parameter_list", m.start("params") - 1, m.end("params") + 1),
            "parameters",
        )
        if m.group("params"):
            at = m.start("params")
            decl = params.add(_Node(src, "parameter_declaration", at, m.end("params")))
            word = re.match(r"\w+", m.group("params"))
            assert word is not None
            decl.add(_Node(src, "identifier", at, at + word.end()), "name")
        brace = src.index("{", m.end("params"))
        node.add(_Node(src, "block", brace, m.end()), "body")
    for w in re.finditer(r"[A-Za-z_]\w*", src):
        root.add(_Node(src, "identifier", w.start(), w.end()))
    return root


def _module(path: str, text: str) -> cm.Module | None:
    if not path.endswith(".go"):
        return None
    model = object.__new__(cm._TreeSitter)
    model.lang = cm.LANGS["go"]
    model.path = path
    model.src = text.encode()
    model.lines = text.splitlines()
    model.tree = cast(Any, SimpleNamespace(root_node=_tree(text)))
    return model.module()


@pytest.mark.parametrize(
    "receiver, expected",
    [
        ("(s *Stack[T])", "Stack"),
        ("(s Stack[T])", "Stack"),
        ("(Stack[T])", "Stack"),
        ("(*Stack[T])", "Stack"),
        ("(p *Pair[K, V])", "Pair"),
        ("(r Ring[ T ])", "Ring"),
        ("(c *Client)", "Client"),
        ("(c Client)", "Client"),
        ("()", ""),
    ],
)  # fmt: skip
def test_receiver_type_drops_type_parameters(receiver: str, expected: str) -> None:
    assert cm._go_receiver_type(receiver) == expected


def test_methods_on_generic_types_are_scoped_by_the_type() -> None:
    module = _module("stack/stack.go", SRC)
    assert module is not None
    assert {f.qualname for f in module.functions} == QUALNAMES
    assert set(module.public()) == QUALNAMES  # Queue.Len no longer hides behind Stack.Len


def test_go_generic_receivers_with_the_real_grammar() -> None:
    """The same file through the pinned tree-sitter-go grammar (skipped where only a
    stand-in for tree-sitter is installed)."""
    try:
        module = cm.parse("stack/stack.go", SRC)
    except RuntimeError:
        pytest.skip("tree-sitter grammar not available")
    assert module is not None
    assert {f.qualname for f in module.functions} == QUALNAMES


# ── Breaks, end to end with the stand-in parser ─────────────────────────────────────────

LIB = """package stack

func (s *Stack[T]) Push(v T) {}
func (s *Stack[T]) Len() {}
func (q *Queue[T]) Len() {}
"""
USER = """package app

func Use() { s.Push(1); s.Len(); q.Len() }
"""


def _breaks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, head_lib: str) -> Any:
    monkeypatch.setattr(_langs, "_parse", _module)
    repo = _repo(tmp_path)
    base = _commit(repo, {"stack/stack.go": LIB, "app/app.go": USER}, "base")
    head = _commit(repo, {"stack/stack.go": head_lib}, "head")
    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")
    assert d is not None
    return cast(Any, d)


def test_renaming_a_type_parameter_is_not_a_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    renamed = LIB.replace("[T]", "[E]").replace("v T", "v E")
    d = _breaks(tmp_path, monkeypatch, renamed)
    assert d.items == []
    assert d.gate == "pass"
    assert d.score == 0


def test_removing_a_method_shadowed_by_another_types_method_is_a_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    without_queue_len = LIB.replace("func (q *Queue[T]) Len() {}\n", "")
    d = _breaks(tmp_path, monkeypatch, without_queue_len)
    assert [i.message for i in d.items] == ["public Queue.Len was removed (used in app/app.go)"]
    assert d.gate == "block"
