"""Doc-comment checks read the line tree-sitter means: rows break at ``\\n`` only.

``str.splitlines`` also breaks at form feeds, vertical tabs, ``\\x1c``-``\\x1e``, NEL,
U+2028, U+2029 and a lone ``\\r``. A file with one of those above a declaration used to
make ``has_doc`` read a line one or more rows too high, so a documented function counted
as undocumented and an undocumented one could borrow the doc comment of the line above.
"""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from forge import codemodel as cm

# Characters str.splitlines() treats as line breaks that tree-sitter doesn't.
EXTRA_BREAKS = ["\f", "\v", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029", "\r"]


class _FakeParser:
    def parse(self, src: bytes) -> object:
        return SimpleNamespace(root_node=None)


@pytest.fixture
def ts_model(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A ``_TreeSitter`` built without the grammar wheels (only its line table is used)."""
    monkeypatch.setattr(cm, "_parser", lambda grammar: _FakeParser())

    def build(text: str, lang: str = "cpp", path: str = "geo.cpp") -> Any:
        return cm._TreeSitter(cm.LANGS[lang], path, text)

    return build


def _decl(row: int) -> Any:
    """A stand-in declaration node starting on tree-sitter row ``row`` (0-based)."""
    return cast(Any, SimpleNamespace(start_point=(row, 0)))


@pytest.mark.parametrize("brk", EXTRA_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_extra_break_above_does_not_shift_doc_lookup(ts_model: Any, brk: str) -> None:
    # Rows (tree-sitter): 0 int x, 1 doc comment, 2 helper, 3 area.
    text = f"int x; /*{brk}*/\n// Helper doc.\nint helper();\nint area();\n"
    model = ts_model(text)
    assert model.has_doc(_decl(2)) is True  # helper sits right under its doc comment
    assert model.has_doc(_decl(3)) is False  # area has no doc comment of its own


def test_form_feed_page_break_line(ts_model: Any) -> None:
    # GNU-style ^L page break on a line of its own.
    text = "int x;\n\f\n// Helper doc.\nint helper();\nint area();\n"
    model = ts_model(text)
    assert model.has_doc(_decl(3)) is True
    assert model.has_doc(_decl(4)) is False


def test_go_doc_after_unicode_line_separator_in_comment(ts_model: Any) -> None:
    text = "package geo\n\n// Note:\u2028see below.\n\n// Area returns the area.\nfunc Area() int\n"
    model = ts_model(text, lang="go", path="geo.go")
    assert model.has_doc(_decl(5)) is True


def test_crlf_and_attribute_lines_still_read(ts_model: Any) -> None:
    text = "/// Area doc.\r\n#[inline]\r\npub fn area() {}\r\nfn other() {}\r\n"
    model = ts_model(text, lang="rust", path="geo.rs")
    assert model.has_doc(_decl(2)) is True  # skips the attribute line, finds the doc
    assert model.has_doc(_decl(3)) is False
