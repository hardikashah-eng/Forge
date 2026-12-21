"""Rust items with restricted visibility (pub(crate), pub(super), pub(self), pub(in path))
stay inside their crate, so the code model doesn't count them as public API."""

from __future__ import annotations

import re
from typing import Any, cast

import pytest

from forge import codemodel as cm

SRC = """pub fn open() {}
pub(crate) fn helper() {}
pub(super) fn up() {}
pub(self) fn mine() {}
pub(in crate::a) fn scoped() {}
pub ( crate ) fn spaced() {}
fn private() {}
pub(crate) mod inner { pub fn nested() {} }
pub mod outer { pub fn shown() {} pub(crate) fn kept() {} }
pub(crate) struct Hidden;
pub struct Shown;
"""

PUBLIC = {"open", "outer::shown"}
NOT_PUBLIC = {
    "helper",
    "up",
    "mine",
    "scoped",
    "spaced",
    "private",
    "inner::nested",
    "outer::kept",
}


class _Node:
    """Just enough of tree_sitter.Node for the code model's Rust function walk."""

    def __init__(self, type_: str, start: int, end: int, named: bool = True) -> None:
        self.type = type_
        self.start_byte = start
        self.end_byte = end
        self.is_named = named
        self.children: list[_Node] = []
        self.fields: dict[str, _Node] = {}
        self.parent: _Node | None = None
        self.start_point = (SRC.count("\n", 0, start), 0)
        self.end_point = (SRC.count("\n", 0, end), 0)

    def add(self, child: _Node, field: str | None = None) -> _Node:
        child.parent = self
        self.children.append(child)
        if field:
            self.fields[field] = child
        return child

    @property
    def named_children(self) -> list[_Node]:
        return [c for c in self.children if c.is_named]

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


_ITEM = re.compile(
    r"(?=\S)(?P<vis>pub(?:\s*\([^)]*\))?)?\s*"
    r"(?:(?P<fn>fn) (?P<fname>\w+)\(\) \{\}"
    r"|(?P<mod>mod) (?P<mname>\w+) \{ (?P<body>.*?) \}(?= *$| *\n)"
    r"|(?P<struct>struct) (?P<sname>\w+);)"
)


def _items(parent: _Node, start: int, end: int) -> None:
    for m in _ITEM.finditer(SRC, start, end):
        if m.group("fn"):
            node = parent.add(_Node("function_item", m.start(), m.end()))
            name, params, body = "fname", None, None
        elif m.group("mod"):
            node = parent.add(_Node("mod_item", m.start(), m.end()))
            name = "mname"
        else:
            node = parent.add(_Node("struct_item", m.start(), m.end()))
            name = "sname"
        if m.group("vis"):
            node.add(_Node("visibility_modifier", m.start("vis"), m.end("vis")))
        node.add(_Node("identifier", m.start(name), m.end(name)), "name")
        if m.group("fn"):
            params = _Node("parameters", m.end(name), m.end(name) + 2)
            body = _Node("block", m.end() - 2, m.end())
            node.add(params, "parameters")
            node.add(body, "body")
        elif m.group("mod"):
            decls = node.add(
                _Node("declaration_list", m.start("body") - 2, m.end("body") + 2), "body"
            )
            _items(decls, m.start("body"), m.end("body"))


def _model() -> cm.Module:
    root = _Node("source_file", 0, len(SRC))
    _items(root, 0, len(SRC))
    model = object.__new__(cm._TreeSitter)
    model.lang = cm.LANGS["rust"]
    model.path = "src/lib.rs"
    model.src = SRC.encode()
    model.lines = SRC.splitlines()
    module = cm.Module(language="rust", path="src/lib.rs")
    model._functions(cast(Any, root), [], module, public_scope=True)
    return module


def test_only_bare_pub_is_public_api() -> None:
    fns = {f.qualname: f for f in _model().functions}
    assert set(fns) == PUBLIC | NOT_PUBLIC
    assert set(_model().public()) == PUBLIC


def test_restricted_structs_are_not_public_types() -> None:
    assert _model().public_types == {"Shown"}


@pytest.mark.parametrize(
    "vis, public",
    [
        ("pub", True),
        ("pub(crate)", False),
        ("pub(super)", False),
        ("pub(self)", False),
        ("pub(in crate::a)", False),
        ("pub ( crate )", False),
        ("", False),
    ],
)  # fmt: skip
def test_rust_pub_reads_the_modifier_text(vis: str, public: bool) -> None:
    text = f"{vis} fn f() {{}}".lstrip()
    node = _Node("function_item", 0, len(text))
    if vis:
        node.add(_Node("visibility_modifier", 0, len(vis)))
    model = object.__new__(cm._TreeSitter)
    model.src = text.encode()
    assert model._rust_pub(cast(Any, node)) is public


def test_rust_restricted_visibility_with_the_real_grammar() -> None:
    """The same file through the pinned tree-sitter-rust grammar (skipped where only a
    stand-in for tree-sitter is installed)."""
    try:
        module = cm.parse("src/lib.rs", SRC)
    except RuntimeError:
        pytest.skip("tree-sitter grammar not available")
    assert module is not None
    assert set(module.public()) == PUBLIC
    assert "Hidden" not in module.public_types and "Shown" in module.public_types
