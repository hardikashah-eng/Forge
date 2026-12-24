"""C++ functions declared in a header are public API, even when defined in a source file.

Breaks v2 says C++ public API is "functions declared in headers", but the code model
skipped every declaration (only definitions were kept), so a header of prototypes
(``int area(int w, int h);``, defined in a ``.cpp``) had no public API at all: removing a
prototype that other files call, or adding a required parameter to it, went unseen.
Public prototypes in headers are now kept in ``Module.declarations`` (no other dimension
reads them, since they carry no code) and Breaks compares them like definitions.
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


class _Stub:
    """The parts of tree_sitter.Node the code model's C++ walk reads."""

    def __init__(self, src: str, kind: str, start: int, end: int) -> None:
        self.type = kind
        self.start_byte, self.end_byte = start, end
        self.start_point = (src.count("\n", 0, start), 0)
        self.end_point = (src.count("\n", 0, end), 0)
        self.children: list[_Stub] = []
        self.parent: _Stub | None = None
        self._fields: dict[str, _Stub] = {}

    def put(self, child: _Stub, name: str = "") -> _Stub:
        child.parent = self
        self.children.append(child)
        if name:
            self._fields[name] = child
        return child

    named_children = property(lambda self: self.children)
    child_count = property(lambda self: len(self.children))

    @property
    def prev_named_sibling(self) -> _Stub | None:
        if self.parent is None:
            return None
        kids = self.parent.children
        at = kids.index(self)
        return kids[at - 1] if at else None

    def child_by_field_name(self, name: str) -> _Stub | None:
        return self._fields.get(name)

    def children_by_field_name(self, name: str) -> list[_Stub]:
        return [self._fields[name]] if name in self._fields else []


# One function per line: [static ][type ]name(params) then ";" (a prototype) or "{...}".
_LINE = re.compile(
    r"^[ \t]*(?P<static>static )?(?P<type>[\w:]+[ \t*&]+)?"
    r"(?:\(\*(?P<pointer>\w+)\)|(?P<name>[\w:~]+))\((?P<params>[^)\n]*)\)[ \t]*"
    r"(?P<end>;|\{[^\n]*\})$",
    re.M,
)
_STRUCT = re.compile(r"^struct (?P<name>\w+) \{\n(?P<body>.*?)^\};$", re.M | re.S)
_ACCESS = re.compile(r"^[ \t]*(?P<word>public|private|protected):$", re.M)


def _param(src: str, start: int, end: int) -> _Stub:
    text = src[start:end]
    start += len(text) - len(text.lstrip())
    text = text.strip()
    kind = "optional_parameter_declaration" if "=" in text else "parameter_declaration"
    node = _Stub(src, kind, start, start + len(text))
    words = list(re.finditer(r"[A-Za-z_]\w*", text.split("=")[0]))
    node.put(_Stub(src, "primitive_type", start + words[0].start(), start + words[0].end()), "type")
    if len(words) > 1:
        last = words[-1]
        node.put(_Stub(src, "identifier", start + last.start(), start + last.end()), "declarator")
    return node


def _function(src: str, m: re.Match[str], in_struct: bool) -> _Stub:
    prototype = m.group("end") == ";"
    kind = "function_definition"
    if prototype:
        kind = "field_declaration" if in_struct else "declaration"
    node = _Stub(src, kind, m.start(), m.end())
    if m.group("static"):
        node.put(_Stub(src, "storage_class_specifier", m.start("static"), m.end("static") - 1))
    params_at = m.start("params")
    decl = node.put(_Stub(src, "function_declarator", params_at - 1, m.end("params") + 1))
    node._fields["declarator"] = decl
    if m.group("pointer"):
        inner = _Stub(src, "parenthesized_declarator", m.start("pointer") - 2, m.end("pointer") + 1)
    else:
        inner = _Stub(src, "identifier", m.start("name"), m.end("name"))
    decl.put(inner, "declarator")
    plist = decl.put(_Stub(src, "parameter_list", params_at - 1, m.end("params") + 1), "parameters")
    at = params_at
    for piece in m.group("params").split(",") if m.group("params").strip() else []:
        plist.put(_param(src, at, at + len(piece)))
        at += len(piece) + 1
    if not prototype:
        node.put(_Stub(src, "compound_statement", m.start("end"), m.end("end")), "body")
    return node


def _tree(src: str) -> _Stub:
    """Stand-in syntax tree for the small headers and sources below."""
    root = _Stub(src, "translation_unit", 0, len(src))
    structs = list(_STRUCT.finditer(src))
    for s in structs:
        spec = root.put(_Stub(src, "struct_specifier", s.start(), s.end()))
        spec.put(_Stub(src, "type_identifier", s.start("name"), s.end("name")), "name")
        body = spec.put(
            _Stub(src, "field_declaration_list", s.start("body"), s.end("body")), "body"
        )
        found = [(a.start(), _Stub(src, "access_specifier", a.start("word"), a.end("word")))
                 for a in _ACCESS.finditer(src, s.start("body"), s.end("body"))]  # fmt: skip
        found += [
            (m.start(), _function(src, m, in_struct=True))
            for m in _LINE.finditer(src, s.start("body"), s.end("body"))
        ]
        for _, node in sorted(found, key=lambda pair: pair[0]):
            body.put(node)
    for m in _LINE.finditer(src):
        if not any(s.start() <= m.start() < s.end() for s in structs):
            root.put(_function(src, m, in_struct=False))
    for w in re.finditer(r"[A-Za-z_]\w*", src):
        root.put(_Stub(src, "identifier", w.start(), w.end()))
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


# ── The code model ──────────────────────────────────────────────────────────────────────

HEADER = """int area(int w, int h);
int scale(int, int);
static int helper(int x);
void (*on_change)(int);
int inline_one(int v) {}
struct Grid {
  int at(int i);
  Grid(int n);
private:
  int raw(int i);
};
"""


def test_header_prototypes_are_public_declarations() -> None:
    module = _module("geo/geo.h", HEADER)
    assert module is not None
    declared = {f.qualname: f.params for f in module.declarations}
    assert declared == {
        "area": ("w", "h"),
        "scale": ("int", "int"),  # unnamed parameters stand for their type
        "Grid::at": ("i",),
        "Grid::Grid": ("n",),
    }
    assert all(f.is_public and f.complexity == 0 for f in module.declarations)


def test_declarations_stay_out_of_functions() -> None:
    """Definitions are modelled as before; no other dimension sees a prototype."""
    module = _module("geo/geo.h", HEADER)
    assert module is not None
    assert [f.qualname for f in module.functions] == ["inline_one"]
    assert set(module.public()) == {"inline_one"}


def test_prototypes_in_a_source_file_are_not_api() -> None:
    module = _module("geo/geo.cpp", "int area(int w, int h);\nint area(int w, int h) {}\n")
    assert module is not None
    assert module.declarations == []
    assert [f.qualname for f in module.functions] == ["area"]


def test_lost_and_required_count_repeated_types() -> None:
    def fn(params: tuple[str, ...], required: tuple[str, ...]) -> cm.Function:
        return cm.Function(
            qualname="f", name="f", start=1, end=1, params=params, required=required,
            is_public=True, has_doc=False, complexity=0, nesting=0,
        )  # fmt: skip

    assert _langs.lost_and_required(fn(("int", "int"), ()), fn(("int",), ())) == (["int"], [])
    assert _langs.lost_and_required(fn(("a",), ("a",)), fn(("a", "b"), ("a", "b"))) == ([], ["b"])


# ── Breaks, end to end with the stand-in parser ─────────────────────────────────────────

LIB_H = """int area(int w, int h);
int volume(int w, int h, int d);
int scale(int, int);
struct Grid {
  int at(int i);
};
"""
LIB_CPP = """int area(int w, int h) {}
int volume(int w, int h, int d) {}
int scale(int a, int b) {}
int Grid::at(int i) {}
"""
USER = """int use() { return area(1, 2) + volume(1, 2, 3) + scale(1, 2) + at(0); }
"""


def _breaks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, head: dict[str, str | None]) -> Any:
    monkeypatch.setattr(_langs, "_parse", _module)
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {"geo/geo.h": LIB_H, "geo/geo.cpp": LIB_CPP}
    base = _commit(repo, {**files, "app/app.cpp": USER}, "base")
    rev = _commit(repo, head, "head")
    d = scorecard.score(repo, base, rev, only=["breaks"]).dimension("breaks")
    assert d is not None
    return cast(Any, d)


def _found(d: Any) -> list[tuple[str, str]]:
    return [(i.signal, i.message) for i in d.items]


def test_removing_a_called_prototype_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = _breaks(
        tmp_path,
        monkeypatch,
        {
            "geo/geo.h": LIB_H.replace("int area(int w, int h);\n", ""),
            "geo/geo.cpp": LIB_CPP.replace("int area(int w, int h) {}\n", ""),
        },
    )
    assert _found(d) == [("removed_used", "public area(w, h) was removed (used in app/app.cpp)")]
    assert d.gate == "block"


def test_a_new_required_parameter_on_a_prototype_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    header = LIB_H.replace("area(int w, int h)", "area(int w, int h, int u)")
    d = _breaks(tmp_path, monkeypatch, {"geo/geo.h": header})
    assert _found(d) == [
        ("signature_used", "area(w, h): new required parameter u (used in app/app.cpp)")
    ]
    assert d.gate == "block"


def test_an_unnamed_parameter_dropped_is_seen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = _breaks(
        tmp_path, monkeypatch, {"geo/geo.h": LIB_H.replace("scale(int, int)", "scale(int)")}
    )
    assert _found(d) == [
        ("signature_used", "scale(int, int): removed parameter int (used in app/app.cpp)")
    ]


def test_removing_a_method_prototype_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = _breaks(tmp_path, monkeypatch, {"geo/geo.h": LIB_H.replace("  int at(int i);\n", "")})
    assert _found(d) == [("removed_used", "public Grid::at(i) was removed (used in app/app.cpp)")]


def test_an_uncalled_prototype_removed_is_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unused = LIB_H + "int spare(int s);\n"
    monkeypatch.setattr(_langs, "_parse", _module)
    repo = _repo(tmp_path)
    base = _commit(repo, {"geo/geo.h": unused, "app/app.cpp": USER}, "base")
    rev = _commit(repo, {"geo/geo.h": LIB_H}, "head")
    d = cast(Any, scorecard.score(repo, base, rev, only=["breaks"]).dimension("breaks"))
    assert _found(d) == [("removed_unused", "public spare(s) was removed")]
    assert d.gate == "review"


@pytest.mark.parametrize(
    "header",
    [
        LIB_H + "int area(int w);\n",  # a new overload
        LIB_H.replace("int area(int w, int h);", "int area(int w, int h) {}"),  # made inline
        LIB_H + "int extra(int e);\n",  # a new prototype
    ],
)
def test_compatible_header_changes_are_not_breaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, header: str
) -> None:
    d = _breaks(tmp_path, monkeypatch, {"geo/geo.h": header})
    assert d.items == []
    assert d.gate == "pass"


def test_a_function_both_declared_and_defined_in_the_header_counts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    both = "int area(int w, int h);\nint area(int w, int h) {}\n"
    monkeypatch.setattr(_langs, "_parse", _module)
    repo = _repo(tmp_path)
    base = _commit(repo, {"geo/geo.h": both, "app/app.cpp": USER}, "base")
    rev = _commit(repo, {"geo/geo.h": "int other(int o) {}\n"}, "head")
    d = cast(Any, scorecard.score(repo, base, rev, only=["breaks"]).dimension("breaks"))
    assert _found(d) == [("removed_used", "public area was removed (used in app/app.cpp)")]


def test_prototypes_with_the_real_grammar() -> None:
    """The header through the pinned tree-sitter-cpp grammar (skipped where only a
    stand-in for tree-sitter is installed)."""
    try:
        module = cm.parse("geo/geo.h", HEADER)
    except RuntimeError:
        pytest.skip("tree-sitter grammar not available")
    assert module is not None
    assert {f.qualname for f in module.declarations} == {"area", "scale", "Grid::at", "Grid::Grid"}
    assert [f.qualname for f in module.functions] == ["inline_one"]
