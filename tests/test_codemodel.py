"""The code model gives every language the same functions, tests, imports and names."""

import pytest

from forge import codemodel as cm

GO = """package geo

import (
	"fmt"
	m "example.com/x/mathx"
)

// Area returns the area.
func Area(w, h int) int {
	if w > 0 && h > 0 {
		return w * h
	} else if w == 0 {
		return 0
	} else {
		for i := 0; i < h; i++ {
			if i > 2 || i < 0 {
				fmt.Println(i)
			}
		}
	}
	return m.Abs(w)
}

func (s *Shape) scale(f float64) {}
"""

GO_TEST = """package geo
import "testing"
func TestArea(t *testing.T) {
	if Area(2, 3) != 6 { t.Errorf("bad") }
	assert.Equal(t, 6, Area(2, 3))
}
func TestSkip(t *testing.T) { t.Skip("later"); assert.True(t, true) }
"""

RUST = """use crate::shapes::circle;
/// Area of a box.
pub fn area(w: i32, h: i32) -> i32 {
    if w > 0 && h > 0 { w * h } else if w == 0 { 0 } else { match h { 1 => 1, _ => 2 } }
}
struct Shape;
impl Shape { pub fn scale(&self, f: f64) -> f64 { f } fn private(&self) {} }
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn works() { assert_eq!(area(2, 3), 6); assert!(true); }
    #[test]
    #[ignore]
    fn later() { assert_eq!(1, 1); }
}
"""

TS = """import { util } from "./util";
/** Area of a box. */
export function area(w: number, h = 1): number { return w > 0 && h > 0 ? w * h : 0; }
export const scale = (f: number) => f * 2;
function hidden(x: number) { if (x) { return 1; } else if (!x) { return 2; } else { return 3; } }
export class Box { public size(): number { return 1; } private secret(): void {} }
"""

TS_TEST = """import { area } from "./area";
describe("area", () => {
  it("multiplies", () => { expect(area(2, 3)).toBe(6); expect(true).toBe(true); });
  it.skip("later", () => { expect(area(1, 1)).toBe(1); });
  test("no asserts", () => { area(1, 2); });
});
"""

CPP = """#include "geo.h"
#include <vector>
namespace geo {
/// Area of a box.
int area(int w, int h = 1) {
  if (w > 0 && h > 0) { return w * h; } else if (w == 0) { return 0; } else { return -1; }
}
static int helper(int x) { return x; }
class Box { public: int size() const { return 1; } private: int secret() { return 2; } };
}
"""

CPP_TEST = """#include <gtest/gtest.h>
TEST(Area, Works) { EXPECT_EQ(geo::area(2, 3), 6); EXPECT_TRUE(true); }
TEST(Area, DISABLED_Later) { ASSERT_EQ(1, 1); }
TEST(Area, Skips) { GTEST_SKIP(); EXPECT_EQ(1, 2); }
"""


def _fns(path: str, src: str) -> dict[str, cm.Function]:
    module = cm.parse(path, src)
    assert module is not None
    return {f.qualname: f for f in module.functions}


def _tests(path: str, src: str) -> dict[str, tuple[int, bool, int]]:
    module = cm.parse(path, src)
    assert module is not None
    return {t.name: (t.asserts, t.skipped, t.trivial) for t in module.tests}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("a.py", "python"), ("a.go", "go"), ("a.rs", "rust"), ("a.ts", "typescript"),
        ("a.tsx", "typescript"), ("a.cpp", "cpp"), ("a.h", "cpp"), ("a.md", None),
    ],
)  # fmt: skip
def test_language_detection(path: str, expected: str | None) -> None:
    assert cm.language_of(path) == expected


def test_go_functions_complexity_and_api() -> None:
    fns = _fns("geo/area.go", GO)
    area = fns["Area"]
    # if +1, && +1, else if +1, else +1, for (nest 1) +2, if (nest 2) +3, || +1
    assert (area.complexity, area.nesting) == (10, 3)
    assert area.is_public and area.has_doc
    assert area.params == ("w", "h")
    assert not fns["Shape.scale"].is_public
    module = cm.parse("geo/area.go", GO)
    assert module is not None and module.imports == {"fmt", "example.com/x/mathx"}


def test_go_tests() -> None:
    assert _tests("geo/area_test.go", GO_TEST) == {
        "TestArea": (2, False, 0),
        "TestSkip": (1, True, 1),
    }


def test_rust() -> None:
    fns = _fns("src/lib.rs", RUST)
    assert fns["area"].complexity == 6
    assert fns["area"].is_public and fns["area"].has_doc
    assert fns["Shape::scale"].is_public and not fns["Shape::private"].is_public
    assert _tests("src/lib.rs", RUST) == {"works": (2, False, 1), "later": (1, True, 1)}
    module = cm.parse("src/lib.rs", RUST)
    assert module is not None
    assert all(module.in_test(fns[q]) for q in ("tests::works", "tests::later"))


def test_typescript() -> None:
    fns = _fns("src/area.ts", TS)
    assert fns["area"].required == ("w",)  # h has a default
    assert fns["area"].is_public and fns["area"].has_doc
    assert fns["scale"].is_public
    assert not fns["hidden"].is_public and fns["hidden"].complexity == 3
    assert fns["Box.size"].is_public and not fns["Box.secret"].is_public
    assert _tests("src/area.test.ts", TS_TEST) == {
        "area › multiplies": (2, False, 1),
        "area › later": (1, True, 0),
        "area › no asserts": (0, False, 0),
    }


def test_cpp() -> None:
    fns = _fns("src/geo.h", CPP)
    assert fns["geo::area"].complexity == 4 and fns["geo::area"].required == ("w",)
    assert fns["geo::area"].is_public and fns["geo::area"].has_doc
    assert not fns["geo::helper"].is_public  # static
    assert fns["geo::Box::size"].is_public and not fns["geo::Box::secret"].is_public
    assert _tests("test/geo_test.cpp", CPP_TEST) == {
        "Area.Works": (2, False, 1),
        "Area.DISABLED_Later": (1, True, 1),
        "Area.Skips": (1, True, 0),
    }


def test_python_tests_and_trivial_asserts() -> None:
    src = "import pytest\ndef test_a():\n    assert 1 == 1\n    assert True\n"
    src += "@pytest.mark.skip\ndef test_b():\n    assert x\n"
    assert _tests("tests/test_a.py", src) == {"test_a": (2, False, 1), "test_b": (1, True, 0)}


def test_tokens_normalize_names_and_literals() -> None:
    a = [t for t, _ in cm.tokens("a.go", 'package p\nfunc f() { x := 1; y("s") }\n', True)]
    b = [t for t, _ in cm.tokens("a.go", 'package q\nfunc g() { z := 9; w("t") }\n', True)]
    assert a == b
    assert "0" in a and "S" in a


def test_grammar_versions_are_pinned() -> None:
    versions = cm.grammar_versions()
    assert set(versions) >= {"tree-sitter", "tree-sitter-go", "tree-sitter-cpp"}
