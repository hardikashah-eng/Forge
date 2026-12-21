"""C++ overloads are separate public API, not one function under one name.

``Module.public()`` was keyed by qualified name, so of ``area(int)`` and ``area(int, int)``
only the one defined last was seen. Removing the last one read as "removed parameter h" on
the other; removing the first one wasn't seen at all. Overloads are now keyed by name and
parameter types, and Breaks pairs base and head functions with ``codemodel.match_public``.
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


class _Node:
    """Just enough of tree_sitter.Node for the code model's C++ walk."""

    def __init__(self, src: str, type_: str, start: int, end: int) -> None:
        self.type = type_
        self.start_byte = start
        self.end_byte = end
        self.is_named = type_ != "..."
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


_FUNC = re.compile(
    r"^[ \t]*[\w:<>&* ]+?[ \t&*]+(?P<name>[\w:]+)\((?P<params>[^)\n]*)\)"
    r"(?P<quals>(?:[ \t]*(?:const|&&|&))*)[ \t]*\{[^\n]*\}$",
    re.M,
)
_STRUCT = re.compile(r"^struct (?P<name>\w+) \{\n(?P<body>.*?)^\};$", re.M | re.S)


def _split(params: str, at: int) -> list[tuple[int, int]]:
    """Spans of the comma-separated parameters, ignoring commas inside ``<…>``."""
    spans, depth, start = [], 0, 0
    for i, ch in enumerate(params):
        depth += {"<": 1, ">": -1}.get(ch, 0)
        if ch == "," and depth == 0:
            spans.append((at + start, at + i))
            start = i + 1
    if params.strip():
        spans.append((at + start, at + len(params)))
    return spans


def _param(src: str, start: int, end: int) -> _Node:
    text = src[start:end]
    lead = len(text) - len(text.lstrip())
    start, text = start + lead, text.strip()
    end = start + len(text)
    if text == "...":
        return _Node(src, "...", start, end)
    eq = text.find("=")
    kind = "optional_parameter_declaration" if eq >= 0 else "parameter_declaration"
    node = _Node(src, kind, start, end)
    decl = text[:eq] if eq >= 0 else text
    words = list(re.finditer(r"[A-Za-z_]\w*", decl))
    node.add(_Node(src, "primitive_type", start + words[0].start(), start + words[0].end()), "type")
    last = words[-1]
    if len(words) > 1 and not decl[: last.start()].rstrip().endswith("::"):
        node.add(_Node(src, "identifier", start + last.start(), start + last.end()), "declarator")
    if eq >= 0:
        value = start + eq + 1 + (len(text[eq + 1 :]) - len(text[eq + 1 :].lstrip()))
        node.add(_Node(src, "number_literal", value, end), "default_value")
    return node


def _definition(src: str, m: re.Match[str]) -> _Node:
    node = _Node(src, "function_definition", m.start(), m.end())
    decl = node.add(
        _Node(src, "function_declarator", m.start("name"), m.end("quals")), "declarator"
    )
    decl.add(_Node(src, "identifier", m.start("name"), m.end("name")), "declarator")
    params = decl.add(
        _Node(src, "parameter_list", m.start("params") - 1, m.end("params") + 1), "parameters"
    )
    for start, end in _split(m.group("params"), m.start("params")):
        params.add(_param(src, start, end))
    for q in re.finditer(r"const|&&|&", m.group("quals")):
        kind = "type_qualifier" if q.group() == "const" else "ref_qualifier"
        at = m.start("quals") + q.start()
        decl.add(_Node(src, kind, at, at + len(q.group())))
    node.add(_Node(src, "compound_statement", src.index("{", m.end("quals")), m.end()), "body")
    return node


def _tree(src: str) -> _Node:
    """Stand-in syntax tree: one definition per function line, ``struct X { … };`` blocks,
    and an identifier leaf for every word (so the references index sees callers)."""
    root = _Node(src, "translation_unit", 0, len(src))
    structs = list(_STRUCT.finditer(src))
    for s in structs:
        node = root.add(_Node(src, "struct_specifier", s.start(), s.end()))
        node.add(_Node(src, "type_identifier", s.start("name"), s.end("name")), "name")
        body = node.add(
            _Node(src, "field_declaration_list", s.start("body"), s.end("body")), "body"
        )
        for m in _FUNC.finditer(src, s.start("body"), s.end("body")):
            body.add(_definition(src, m))
    for m in _FUNC.finditer(src):
        if not any(s.start() <= m.start() < s.end() for s in structs):
            root.add(_definition(src, m))
    for w in re.finditer(r"[A-Za-z_]\w*", src):
        root.add(_Node(src, "identifier", w.start(), w.end()))
    return root


def _module(path: str, text: str) -> cm.Module | None:
    if cm.language_of(path) != "cpp":
        return None
    model = object.__new__(cm._TreeSitter)
    model.lang = cm.LANGS["cpp"]
    model.path = path
    model.src = text.encode()
    model.lines = text.splitlines()
    model.tree = cast(Any, SimpleNamespace(root_node=_tree(text)))
    return model.module()


# ── Keys ────────────────────────────────────────────────────────────────────────────────

GRID = """struct Grid {
  int at(int i) {}
  int at(int i) const {}
  int size() {}
};
int area(int w) {}
int area(int w, int h) {}
int area(const std::string& name, std::map<int, int> sizes, double scale = 1.0) {}
int volume(int w) {}
"""


def test_overloads_are_keyed_by_parameter_types() -> None:
    module = _module("geo/grid.h", GRID)
    assert module is not None
    assert set(module.public()) == {
        "Grid::at(int)",
        "Grid::at(int) const",
        "Grid::size",
        "area(int)",
        "area(int, int)",
        "area(const std::string&, std::map<int,int>, double)",
        "volume",  # not overloaded: the plain name, as before
    }


def test_overload_ignores_parameter_names_and_defaults() -> None:
    a = _module("a.h", "int f(const std::string & s, int n = 3) {}\n")
    b = _module("b.h", "int f(const std::string& other, int count) {}\n")
    assert a is not None and b is not None
    assert a.functions[0].overload == b.functions[0].overload == "(const std::string&, int)"
    assert a.functions[0].params == ("s", "n")


def test_other_languages_have_no_overload() -> None:
    module = cm.parse("m.py", "def f(a):\n    pass\n")
    assert module is not None
    assert module.functions[0].overload == ""
    assert set(module.public()) == {"f"}


def _fn(qualname: str, overload: str = "", params: tuple[str, ...] = ()) -> cm.Function:
    return cm.Function(
        qualname=qualname, name=qualname.split("::")[-1], start=1, end=1, params=params,
        required=params, is_public=True, has_doc=False, complexity=0, nesting=0,
        overload=overload,
    )  # fmt: skip


def _api(*fns: cm.Function) -> dict[str, cm.Function]:
    return cm.Module(language="cpp", path="x.h", functions=list(fns)).public()


def test_match_public_pairs_an_overload_set_that_grows() -> None:
    old = _api(_fn("f", "(int)"))
    new = _api(_fn("f", "(int)"), _fn("f", "(int, int)"))
    assert cm.match_public(old, new) == {"f": new["f(int)"]}


def test_match_public_reports_the_overload_that_went() -> None:
    old = _api(_fn("f", "(int)"), _fn("f", "(int, int)"))
    new = _api(_fn("f", "(int, int)"))
    assert cm.match_public(old, new) == {"f(int)": None, "f(int, int)": new["f"]}


def test_match_public_pairs_one_changed_overload() -> None:
    old = _api(_fn("f", "(int)"), _fn("f", "(int, int)"))
    new = _api(_fn("f", "(int)"), _fn("f", "(long, long)"))
    pairs = cm.match_public(old, new)
    assert pairs == {"f(int)": new["f(int)"], "f(int, int)": new["f(long, long)"]}


def test_match_public_keeps_plain_names_as_before() -> None:
    old = {"a": _fn("a"), "b": _fn("b")}
    new = {"a": _fn("a", params=("x",))}
    assert cm.match_public(old, new) == {"a": new["a"], "b": None}


# ── Breaks, end to end with the stand-in parser ─────────────────────────────────────────

LIB = """int area(int w) {}
int area(int w, int h) {}
int volume(int w) {}
"""
USER = """int use() { return area(1) + area(1, 2) + volume(3); }
"""


def _score(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, head_lib: str, dim: str) -> Any:
    monkeypatch.setattr(_langs, "_parse", _module)
    repo = _repo(tmp_path)
    base = _commit(repo, {"geo/geo.h": LIB, "app/app.cpp": USER}, "base")
    head = _commit(repo, {"geo/geo.h": head_lib}, "head")
    d = scorecard.score(repo, base, head, only=[dim]).dimension(dim)
    assert d is not None
    return cast(Any, d)


def _messages(d: Any, signal: str | None = None) -> list[str]:
    return [i.message for i in d.items if signal is None or i.signal == signal]


def test_removing_the_last_overload_is_a_removal_not_a_lost_parameter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = _score(tmp_path, monkeypatch, LIB.replace("int area(int w, int h) {}\n", ""), "breaks")
    assert _messages(d) == ["public area(int, int) was removed (used in app/app.cpp)"]
    assert [i.signal for i in d.items] == ["removed_used"]
    assert d.gate == "block"


def test_removing_the_first_overload_is_seen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = _score(tmp_path, monkeypatch, LIB.replace("int area(int w) {}\n", ""), "breaks")
    assert _messages(d) == ["public area(int) was removed (used in app/app.cpp)"]
    assert d.gate == "block"


def test_adding_an_overload_is_not_a_break(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = _score(tmp_path, monkeypatch, LIB + "int area(int w, int h, int d) {}\n", "breaks")
    assert d.items == []
    assert d.gate == "pass"


def test_changing_one_overloads_types_is_not_a_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = LIB.replace("area(int w, int h)", "area(long w, long h)")
    d = _score(tmp_path, monkeypatch, changed, "breaks")
    assert d.items == []
    assert d.gate == "pass"


def test_a_function_that_isnt_overloaded_is_compared_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = _score(
        tmp_path, monkeypatch, LIB.replace("volume(int w)", "volume(int w, int h)"), "breaks"
    )
    assert _messages(d) == ["volume: new required parameter h (used in app/app.cpp)"]
    assert d.gate == "block"


def test_a_new_overload_counts_as_a_new_public_symbol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = _score(tmp_path, monkeypatch, LIB + "int area(int w, int h, int d) {}\n", "maintainability")
    assert _messages(d, "docs") == ["new public area(int, int, int) has no doc comment"]


def test_a_new_overload_counts_as_new_shared_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cm, "tokens", lambda path, text, normalize: [])  # no clone check here
    d = _score(tmp_path, monkeypatch, LIB + "int area(int w, int h, int d) {}\n", "reusability")
    assert _messages(d, "shared_api") == [
        "new public area(int, int, int) has no doc comment and test"
    ]


def test_overloads_with_the_real_grammar() -> None:
    """The same file through the pinned tree-sitter-cpp grammar (skipped where only a
    stand-in for tree-sitter is installed)."""
    try:
        module = cm.parse("geo/grid.h", GRID)
    except RuntimeError:
        pytest.skip("tree-sitter grammar not available")
    assert module is not None
    assert set(module.public()) == {
        "Grid::at(int)",
        "Grid::at(int) const",
        "Grid::size",
        "area(int)",
        "area(int, int)",
        "area(const std::string&, std::map<int,int>, double)",
        "volume",
    }
