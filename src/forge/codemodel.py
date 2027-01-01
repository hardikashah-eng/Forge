"""One syntax model for every supported language: Python, Go, Rust, TypeScript and C++.

Every dimension that looks at code (complexity, readability, scope, reusability,
maintainability, breaks, risk, structure) and the test-integrity checks read source through
this module, so each language is measured the same way. Python uses the standard ``ast``
module; Go, Rust, TypeScript and C++ use tree-sitter grammars that are pinned Python
packages and bundled with Forge, so parsing never touches the network and never runs
the code being parsed.

The model is deliberately small:

- ``Function``: a function or method, with its qualified name, line span, parameters,
  whether it's public API, whether it's documented, its cognitive complexity and its
  deepest nesting.
- ``TestCase``: a test, with how many assertions it makes, whether it's skipped and how
  many of its assertions are trivially true (``assert True``, ``expect(true).toBe(true)``).
- ``Module``: the functions, tests, imports and names used in one file.
"""

from __future__ import annotations

import ast
import dataclasses
import io
import keyword
import re
import tokenize
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from functools import lru_cache

import tree_sitter as ts
import tree_sitter_cpp
import tree_sitter_go
import tree_sitter_rust
import tree_sitter_typescript

from forge import pyast

Token = tuple[str, int]  # (normalized text, line)


@dataclass(frozen=True)
class Function:
    qualname: str
    name: str
    start: int
    end: int
    params: tuple[str, ...]
    required: tuple[str, ...]
    is_public: bool
    has_doc: bool
    complexity: int
    nesting: int
    decorated: bool = False
    overload: str = ""  # C++ only: parameter types and qualifiers, e.g. "(int, long) const"

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    def touches(self, lines: set[int]) -> bool:
        return any(self.start <= line <= self.end for line in lines)


@dataclass(frozen=True)
class TestCase:
    name: str
    start: int
    end: int
    asserts: int
    skipped: bool
    trivial: int  # assertions that can never fail
    # The name test runners' reports give it, where that differs from ``name``: pytest names
    # a test in a unittest class not called Test… by the method alone (see testrun._junit).
    report_name: str = ""


@dataclass
class Module:
    language: str
    path: str
    functions: list[Function] = field(default_factory=list)
    # C++ only: public function declarations (prototypes) in a header, which are public
    # API but carry no code, so no other dimension reads them; Breaks compares them.
    declarations: list[Function] = field(default_factory=list)
    tests: list[TestCase] = field(default_factory=list)
    imports: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)
    public_types: set[str] = field(default_factory=set)

    def public(self) -> dict[str, Function]:
        """Public functions by qualified name. C++ overloads (two or more public
        definitions with one qualified name) are keyed by name and parameter types,
        ``ns::f(int)``, so none hides another; every other function keeps its plain name."""
        found = [f for f in self.functions if f.is_public]
        names = Counter(f.qualname for f in found)
        return {
            f.qualname + f.overload if names[f.qualname] > 1 and f.overload else f.qualname: f
            for f in found
        }

    def in_test(self, fn: Function) -> bool:
        """True for a function that is itself a test (e.g. Rust ``#[test]`` in a source file)."""
        return any(t.start <= fn.start and fn.end <= t.end for t in self.tests)


def match_public(old: dict[str, Function], new: dict[str, Function]) -> dict[str, Function | None]:
    """Each base key of ``Module.public()`` mapped to the same function at the head, or
    None when it's gone.

    Keys that are equal pair first, then C++ overloads with the same name and parameter
    types. What's left of one name pairs only when exactly one function of that name is
    left on each side (a single function whose parameters changed); otherwise the base
    overloads left over have no counterpart."""
    pairs: dict[str, str | None] = {k: k for k in old if k in new}
    taken = set(pairs)
    by_overload = {(f.qualname, f.overload): k for k, f in new.items() if k not in taken}
    for key, func in old.items():
        found = by_overload.get((func.qualname, func.overload))
        if key not in pairs and found is not None and found not in taken:
            pairs[key] = found
            taken.add(found)
    left_old: dict[str, list[str]] = {}
    left_new: dict[str, list[str]] = {}
    for key, func in old.items():
        if key not in pairs:
            left_old.setdefault(func.qualname, []).append(key)
    for key, func in new.items():
        if key not in taken:
            left_new.setdefault(func.qualname, []).append(key)
    for qualname, keys in left_old.items():
        heads = left_new.get(qualname, [])
        single = len(keys) == 1 and len(heads) == 1
        for key in keys:
            pairs[key] = heads[0] if single else None
    return {key: new[found] if found is not None else None for key, found in pairs.items()}


_SUFFIXES: dict[str, str] = {
    ".py": "python",
    ".go": "go",
    ".rs": "rust",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".c": "cpp",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".h": "cpp",
    ".hh": "cpp",
    ".hpp": "cpp",
    ".hxx": "cpp",
}


def grammar_versions() -> dict[str, str]:
    """Versions of the parsers in use; part of what makes a score reproducible."""
    from importlib.metadata import version

    names = (
        "tree-sitter",
        "tree-sitter-cpp",
        "tree-sitter-go",
        "tree-sitter-rust",
        "tree-sitter-typescript",
    )
    return {name: version(name) for name in names}


def language_of(path: str) -> str | None:
    """The code-model language for a path, from its suffix."""
    for suffix, language in _SUFFIXES.items():
        if path.endswith(suffix):
            return language
    return None


def parse(path: str, text: str | None) -> Module | None:
    """Parse one file into the model, or ``None`` if the language is unknown or the file
    can't be parsed."""
    language = language_of(path)
    if language is None or text is None:
        return None
    if language == "python":
        return _py_with_unittest_tests(_python(path, text), text)
    return _TreeSitter(LANGS[language], path, text).module()


def tokens(path: str, text: str, normalize_names: bool) -> list[Token]:
    """Code tokens without comments or whitespace. Literals become ``0`` and ``S``; with
    ``normalize_names`` every identifier becomes ``N``. Used for clone detection."""
    language = language_of(path)
    if language == "python":
        return _python_tokens(text, normalize_names)
    if language is None:
        return []
    return _TreeSitter(LANGS[language], path, text).tokens(normalize_names)


def comment_lines(path: str, text: str) -> set[int]:
    """Lines that hold a comment (Python: ``#`` comments; others: the grammar's comments)."""
    language = language_of(path)
    if language is None:
        return set()
    if language == "python":
        try:
            found = tokenize.generate_tokens(io.StringIO(text).readline)
            return {t.start[0] for t in found if t.type == tokenize.COMMENT}
        except (tokenize.TokenError, SyntaxError):
            return set()
    return _TreeSitter(LANGS[language], path, text).comment_lines()


def function_tokens(path: str, text: str, fn: Function, normalize_names: bool) -> list[Token]:
    return [t for t in tokens(path, text, normalize_names) if fn.start <= t[1] <= fn.end]


# ── Python ──────────────────────────────────────────────────────────────────────────────

_PY_SKIP_WORDS = ("skip", "xfail", "expectedFailure")


def _py_own_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """The statements of a module or class body, also inside its ``if``/``try``/``with``
    blocks, but not inside the functions and classes it defines."""
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield node
        for block in ("body", "orelse", "finalbody"):
            yield from _py_own_statements(getattr(node, block, []))
        for handler in getattr(node, "handlers", []):
            yield from _py_own_statements(handler.body)


def _py_names_skip(mark: ast.expr) -> bool:
    """Whether a mark or decorator names a skip (``pytest.mark.skipif(...)``), by its callee."""
    callee = mark.func if isinstance(mark, ast.Call) else mark
    return any(w in ast.unparse(callee) for w in _PY_SKIP_WORDS)


def _py_pytestmark(node: ast.stmt) -> ast.expr | None:
    """The value a statement assigns to ``pytestmark``, if it assigns one."""
    if isinstance(node, ast.Assign):
        targets, value = node.targets, node.value
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
        targets, value = [node.target], node.value
    else:
        return None
    named = any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in targets)
    return value if named else None


def _py_skips_all(node: ast.stmt) -> bool:
    """Whether one statement of a module or class body skips all of its tests:
    ``pytestmark`` set to a skip or xfail mark (alone or in a list), or
    ``pytest.skip(..., allow_module_level=True)``."""
    value = _py_pytestmark(node)
    if value is not None:
        marks = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
        return any(_py_names_skip(m) for m in marks)
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        call = node.value
        named_skip = ast.unparse(call.func).rsplit(".", 1)[-1] == "skip"
        return named_skip and any(k.arg == "allow_module_level" for k in call.keywords)
    return False


def _py_skipped_prefixes(body: list[ast.stmt], prefix: str = "") -> Iterator[str]:
    """Name prefixes of the tests that a module's or ``Test*`` class's own statements skip
    as a whole: ``""`` for the module, ``"TestX."`` for a class."""
    if any(_py_skips_all(node) for node in _py_own_statements(body)):
        yield prefix
        return
    for node in body:
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            yield from _py_skipped_prefixes(node.body, f"{prefix}{node.name}.")


def _py_with_body_skips(tree: ast.Module, tests: list[TestCase]) -> list[TestCase]:
    """``tests`` with those in a module or class that is skipped as a whole marked skipped."""
    prefixes = tuple(_py_skipped_prefixes(tree.body))
    return [
        dataclasses.replace(t, skipped=True) if t.name.startswith(prefixes) else t for t in tests
    ]


def _python(path: str, text: str) -> Module | None:
    tree = pyast.parse(text)
    if tree is None:
        return None
    module = Module(language="python", path=path)
    for fn in pyast.functions(tree):
        module.functions.append(
            Function(
                qualname=fn.qualname,
                name=fn.name,
                start=fn.start,
                end=fn.end,
                params=fn.params,
                required=fn.required,
                is_public=fn.is_public,
                has_doc=fn.has_doc,
                complexity=pyast.cognitive_complexity(fn.node),
                nesting=pyast.max_nesting(fn.node),
                decorated=bool(fn.node.decorator_list),
            )
        )
    for name, node in pyast.public_symbols(tree).items():
        if isinstance(node, ast.ClassDef):
            module.public_types.add(name)
    name = pyast.module_name(path)
    module.imports = pyast.imports(tree, name, path.endswith("__init__.py"))
    module.names = pyast.names_used(tree)
    module.tests = _py_with_body_skips(tree, _python_tests(tree))
    return module


def _py_is_trivial(node: ast.AST) -> bool:
    if isinstance(node, ast.Assert):
        test = node.test
        return isinstance(test, ast.Constant) and bool(test.value) and test.value is not ...
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        args = node.args
        if node.func.attr == "assertTrue" and args:
            return isinstance(args[0], ast.Constant) and bool(args[0].value)
        if node.func.attr == "assertEqual" and len(args) >= 2:
            return ast.dump(args[0]) == ast.dump(args[1])
    return False


def _py_skip_decorated(decorators: list[ast.expr]) -> bool:
    """Whether any of these decorators skips a test or class: only what one names counts
    (``pytest.mark.skipif``, ``unittest.skip``), never its arguments, so
    ``@mock.patch("app.skip_cache")`` or a parametrize value of "skip" doesn't."""
    callees = (ast.unparse(d.func if isinstance(d, ast.Call) else d) for d in decorators)
    return any(w in name for name in callees for w in _PY_SKIP_WORDS)


def _python_tests(tree: ast.Module) -> list[TestCase]:
    """Every ``test*`` function, also inside ``Test*`` classes, with its assertion counts
    and whether a decorator, its class or a skip call inside it skips it. An assertion is an
    ``assert`` statement or a call to anything named ``assert*`` or ``raises``, whether
    called as an attribute (``self.assertEqual``, ``np.testing.assert_allclose``) or by a
    name imported on its own (``assert_identical``, ``raises``)."""
    found: list[TestCase] = []

    def visit(body: list[ast.stmt], class_skipped: bool, prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                visit(
                    node.body,
                    class_skipped or _py_skip_decorated(node.decorator_list),
                    f"{prefix}{node.name}.",
                )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                node.name.startswith("test")
            ):
                asserts = trivial = 0
                skip_call = False
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Assert):
                        asserts += 1
                    elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                        attr = sub.func.attr
                        if attr.startswith("assert") or attr == "raises":
                            asserts += 1
                        if attr in ("skip", "skipTest", "xfail"):
                            skip_call = True
                    elif isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name):
                        # Imported helpers count like their attribute form: numpy's
                        # assert_array_equal, xarray's assert_identical, pytest's raises.
                        name = sub.func.id
                        if name.startswith("assert") or name == "raises":
                            asserts += 1
                        if name in ("skip", "xfail"):
                            skip_call = True
                    if _py_is_trivial(sub):
                        trivial += 1
                found.append(
                    TestCase(
                        name=prefix + node.name,
                        start=node.lineno,
                        end=node.end_lineno or node.lineno,
                        asserts=asserts,
                        skipped=class_skipped
                        or _py_skip_decorated(node.decorator_list)
                        or skip_call,
                        trivial=trivial,
                    )
                )

    visit(tree.body, False, "")
    return found


def _py_with_unittest_tests(module: Module | None, text: str) -> Module | None:
    """``module`` with the tests of its unittest classes not named ``Test…`` added: pytest
    collects every ``unittest.TestCase`` subclass whatever its name, ``Test…`` classes
    are already searched."""
    tree = pyast.parse(text) if module is not None and "TestCase" in text else None
    if module is None or tree is None:
        return module
    unittest_classes = _py_unittest_classes(tree)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name in unittest_classes:
            module.tests += _py_class_tests(node)
    return module


def _py_unittest_classes(tree: ast.Module) -> set[str]:
    """The module's classes not named ``Test…`` that subclass unittest's ``TestCase``: a
    base named ``…TestCase`` (``unittest.TestCase``, ``IsolatedAsyncioTestCase``, Django's)
    or another such class of this module. Bases imported under other names aren't followed."""
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    found: set[str] = set()
    for _ in classes:  # each pass adds the subclasses of the last pass's classes
        for cls in classes:
            bases = [ast.unparse(b).rsplit(".", 1)[-1] for b in cls.bases]
            if any(b.endswith("TestCase") or b in found for b in bases):
                found.add(cls.name)
    return {name for name in found if not name.startswith("Test")}


def _py_class_tests(cls: ast.ClassDef) -> list[TestCase]:
    """The tests of one class, found as in a ``Test…`` class (its skip decorators too),
    named ``Class.test_x`` and reported as pytest reports them."""
    alias = ast.ClassDef(
        name="Test",
        bases=[],
        keywords=[],
        body=cls.body,
        decorator_list=cls.decorator_list,
        type_params=[],
    )
    tests = _python_tests(ast.Module(body=[alias], type_ignores=[]))
    return [
        _py_with_report_name(replace(t, name=cls.name + t.name[len(alias.name) :])) for t in tests
    ]


def _py_with_report_name(test: TestCase) -> TestCase:
    """A test with the name pytest's report gives it: reports keep only the ``Test…`` classes
    inside the innermost other class, so ``AddCase.test_add`` is reported as ``test_add``."""
    parts = test.name.split(".")
    other = [i for i, part in enumerate(parts[:-1]) if not part.startswith("Test")]
    if not other:
        return test
    return replace(test, report_name=".".join(parts[other[-1] + 1 :]))


_PY_SKIP_TOKENS = {
    tokenize.COMMENT,
    tokenize.NL,
    tokenize.NEWLINE,
    tokenize.INDENT,
    tokenize.DEDENT,
    tokenize.ENCODING,
    tokenize.ENDMARKER,
}


def _python_tokens(text: str, normalize_names: bool) -> list[Token]:
    out: list[Token] = []
    fstring = {
        getattr(tokenize, n)
        for n in ("FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END")
        if hasattr(tokenize, n)
    }
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in _PY_SKIP_TOKENS:
                continue
            value = tok.string
            if tok.type == tokenize.NUMBER:
                value = "0"
            elif tok.type == tokenize.STRING or tok.type in fstring:
                value = "S"
            elif normalize_names and tok.type == tokenize.NAME and not keyword.iskeyword(value):
                value = "N"
            out.append((value, tok.start[0]))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return []
    return out


# ── tree-sitter languages ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Lang:
    name: str
    grammar: Callable[[], object]
    tsx_grammar: Callable[[], object] | None
    if_types: frozenset[str]
    branch_types: frozenset[str]  # +1 plus nesting, and nest their bodies
    nesting_types: frozenset[str]  # count toward the deepest nesting
    lambda_types: frozenset[str]
    else_types: frozenset[str]
    comment_types: frozenset[str]
    string_types: frozenset[str]
    number_types: frozenset[str]
    doc_prefixes: tuple[str, ...]


def _f(*items: str) -> frozenset[str]:
    return frozenset(items)


LANGS: dict[str, Lang] = {
    "go": Lang(
        name="go",
        grammar=tree_sitter_go.language,
        tsx_grammar=None,
        if_types=_f("if_statement"),
        branch_types=_f(
            "for_statement",
            "expression_switch_statement",
            "type_switch_statement",
            "select_statement",
        ),
        nesting_types=_f(
            "if_statement",
            "for_statement",
            "expression_switch_statement",
            "type_switch_statement",
            "select_statement",
        ),
        lambda_types=_f("func_literal"),
        else_types=_f(),
        comment_types=_f("comment"),
        string_types=_f("interpreted_string_literal", "raw_string_literal", "rune_literal"),
        number_types=_f("int_literal", "float_literal", "imaginary_literal"),
        doc_prefixes=("//",),
    ),
    "rust": Lang(
        name="rust",
        grammar=tree_sitter_rust.language,
        tsx_grammar=None,
        if_types=_f("if_expression"),
        branch_types=_f(
            "match_expression", "while_expression", "loop_expression", "for_expression"
        ),
        nesting_types=_f(
            "if_expression",
            "match_expression",
            "while_expression",
            "loop_expression",
            "for_expression",
        ),
        lambda_types=_f("closure_expression"),
        else_types=_f("else_clause"),
        comment_types=_f("line_comment", "block_comment"),
        string_types=_f("string_literal", "raw_string_literal", "char_literal"),
        number_types=_f("integer_literal", "float_literal"),
        doc_prefixes=("///", "//!", "/**", "#[doc"),
    ),
    "typescript": Lang(
        name="typescript",
        grammar=tree_sitter_typescript.language_typescript,
        tsx_grammar=tree_sitter_typescript.language_tsx,
        if_types=_f("if_statement"),
        branch_types=_f(
            "for_statement",
            "for_in_statement",
            "while_statement",
            "do_statement",
            "switch_statement",
            "catch_clause",
            "ternary_expression",
        ),
        nesting_types=_f(
            "if_statement",
            "for_statement",
            "for_in_statement",
            "while_statement",
            "do_statement",
            "switch_statement",
            "try_statement",
        ),
        lambda_types=_f("arrow_function", "function_expression", "function"),
        else_types=_f("else_clause"),
        comment_types=_f("comment"),
        string_types=_f("string", "template_string", "regex"),
        number_types=_f("number"),
        doc_prefixes=("/**", "*", "//"),
    ),
    "cpp": Lang(
        name="cpp",
        grammar=tree_sitter_cpp.language,
        tsx_grammar=None,
        if_types=_f("if_statement"),
        branch_types=_f(
            "for_statement",
            "for_range_loop",
            "while_statement",
            "do_statement",
            "switch_statement",
            "catch_clause",
            "conditional_expression",
        ),
        nesting_types=_f(
            "if_statement",
            "for_statement",
            "for_range_loop",
            "while_statement",
            "do_statement",
            "switch_statement",
            "try_statement",
        ),
        lambda_types=_f("lambda_expression"),
        else_types=_f("else_clause"),
        comment_types=_f("comment"),
        string_types=_f(
            "string_literal", "raw_string_literal", "char_literal", "concatenated_string"
        ),
        number_types=_f("number_literal"),
        doc_prefixes=("///", "//!", "/**", "/*!", "*", "//"),
    ),
}

# JavaScript is read as TypeScript's untyped subset: the same functions, tests, imports and
# measurements, with the TSX grammar so JSX parses in any JavaScript file. Its modules carry
# the language "typescript", so every dimension scores it as TypeScript.
JS_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx")
LANGS["javascript"] = Lang(
    **{**LANGS["typescript"].__dict__, "grammar": tree_sitter_typescript.language_tsx}
)


def is_javascript(path: str) -> bool:
    """A JavaScript file (which the model reads as TypeScript)."""
    return path.endswith(JS_SUFFIXES)


_BOOL_OPS = {"&&", "||"}
_GTEST = {"TEST", "TEST_F", "TEST_P", "TYPED_TEST", "TYPED_TEST_P", "FRIEND_TEST"}
_CATCH = {"TEST_CASE", "SCENARIO", "TEST_CASE_METHOD", "TEMPLATE_TEST_CASE"}
_CPP_ASSERT = re.compile(
    r"^(EXPECT|ASSERT)_[A-Z_]+$|^(REQUIRE|CHECK)(_[A-Z_]+)?$|^(STATIC_)?REQUIRE$"
)
_GO_ASSERT_FIELDS = {"Error", "Errorf", "Fatal", "Fatalf", "Fail", "FailNow"}
_RUST_ASSERT = re.compile(r"^(debug_)?assert(_eq|_ne|_matches)?$|^(prop_)?assert\w*$")
_TS_TEST_FUNCS = {"it", "test", "xit", "xtest", "fit"}
_TS_SUITES = {"describe", "xdescribe", "fdescribe", "suite"}


def _kids(node: ts.Node | None) -> list[ts.Node]:
    return list(node.named_children) if node is not None else []


def _go_receiver_type(receiver: str) -> str:
    """The type a Go method belongs to, from its receiver's source text.

    ``(s *Stack[T])`` gives ``Stack``: a generic receiver's type parameters are dropped,
    since they are names chosen per method, not the type. Empty if there is no type.
    """
    names = re.findall(r"[A-Za-z_]\w*", re.sub(r"\[[^\]]*\]", " ", receiver).replace("*", " "))
    return names[-1] if names else ""


@lru_cache(maxsize=8)
def _parser(grammar: Callable[[], object]) -> ts.Parser:
    return ts.Parser(ts.Language(grammar()))


class _TreeSitter:
    def __init__(self, lang: Lang, path: str, text: str) -> None:
        self.lang = lang
        self.path = path
        self.src = text.encode("utf-8", errors="replace")
        # Rows as tree-sitter counts them: it breaks lines at "\n" only, while
        # str.splitlines() also breaks at \f, \v, \x1c-\x1e, \x85, U+2028, U+2029 and a
        # lone \r, which would shift every row below such a character.
        self.lines = text.split("\n")
        grammar = lang.tsx_grammar if lang.tsx_grammar and path.endswith(".tsx") else lang.grammar
        self.tree = _parser(grammar).parse(self.src)

    # helpers ---------------------------------------------------------------------------

    def text(self, node: ts.Node | None) -> str:
        if node is None:
            return ""
        return self.src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")

    def walk(self, node: ts.Node) -> Iterator[ts.Node]:
        stack = [node]
        while stack:
            current = stack.pop()
            yield current
            stack.extend(reversed(current.children))

    def has_doc(self, node: ts.Node) -> bool:
        line = node.start_point[0] - 1  # 0-based index of the line above
        while line >= 0:
            stripped = self.lines[line].strip()
            if stripped.startswith(("#[", "@", "template", "[[")) and not stripped.startswith(
                "#[doc"
            ):
                line -= 1
                continue
            return bool(stripped.startswith(self.lang.doc_prefixes) or stripped.endswith("*/"))
        return False

    # model -----------------------------------------------------------------------------

    def module(self) -> Module | None:
        root = self.tree.root_node
        module = Module(language=self.lang.name, path=self.path)
        self._functions(root, [], module, public_scope=True)
        if self.lang.name == "cpp":
            overloads = self._cpp_overloads(root)
            module.functions = [
                replace(f, overload=overloads.get((f.start, f.end), "")) for f in module.functions
            ]
        module.tests = self._tests(root)
        module.imports = self._imports(root)
        module.names = {
            self.text(n)
            for n in self.walk(root)
            if n.child_count == 0 and n.type.endswith("identifier")
        }
        return module

    def comment_lines(self) -> set[int]:
        lines: set[int] = set()
        for node in self.walk(self.tree.root_node):
            if node.type in self.lang.comment_types:
                lines.update(range(node.start_point[0] + 1, node.end_point[0] + 2))
        return lines

    def tokens(self, normalize_names: bool) -> list[Token]:
        out: list[Token] = []
        for node in self.walk(self.tree.root_node):
            if node.type in self.lang.comment_types:
                continue
            line = node.start_point[0] + 1
            if node.type in self.lang.string_types:
                out.append(("S", line))
                continue
            if node.child_count:
                continue
            if self._inside_literal(node):
                continue
            value = self.text(node)
            if node.type in self.lang.number_types:
                value = "0"
            elif normalize_names and node.type.endswith("identifier"):
                value = "N"
            if value.strip():
                out.append((value, line))
        return out

    def _inside_literal(self, node: ts.Node) -> bool:
        parent = node.parent
        while parent is not None:
            if parent.type in self.lang.string_types or parent.type in self.lang.comment_types:
                return True
            parent = parent.parent
        return False

    # functions -------------------------------------------------------------------------

    def _functions(
        self, node: ts.Node, scope: list[str], module: Module, public_scope: bool
    ) -> None:
        for child in node.named_children:
            handled = self._function(child, scope, module, public_scope)
            if handled:
                continue
            nested_scope, nested_public = self._scope(child, scope, public_scope, module)
            if nested_scope is not None:
                self._functions(child, nested_scope, module, nested_public)
            elif child.type in (
                "export_statement",
                "declaration_list",
                "field_declaration_list",
                "template_declaration",
                "linkage_specification",
                "lexical_declaration",
                "variable_declaration",
                "preproc_if",
                "preproc_ifdef",
                "preproc_else",
            ):
                self._functions(child, scope, module, public_scope)

    def _scope(
        self, node: ts.Node, scope: list[str], public: bool, module: Module
    ) -> tuple[list[str] | None, bool]:
        lang = self.lang.name
        t = node.type
        if lang == "rust" and t == "impl_item":
            name = self.text(node.child_by_field_name("type")).split("<")[0]
            return [*scope, name], public
        if lang == "rust" and t in ("trait_item", "mod_item"):
            name = self.text(node.child_by_field_name("name"))
            vis = self._rust_pub(node)
            if t == "trait_item" and vis:
                module.public_types.add(name)
            return [*scope, name], public and (vis or t == "trait_item")
        if lang == "typescript" and t in (
            "class_declaration",
            "abstract_class_declaration",
            "class",
            "interface_declaration",
        ):
            name = self.text(node.child_by_field_name("name"))
            exported = node.parent is not None and node.parent.type == "export_statement"
            if exported:
                module.public_types.add(name)
            body = node.child_by_field_name("body")
            if body is not None:
                self._functions(body, [*scope, name], module, exported)
            return None, public
        if lang == "cpp" and t == "namespace_definition":
            name = self.text(node.child_by_field_name("name"))
            body = node.child_by_field_name("body")
            if body is not None:
                anonymous = not name
                self._functions(
                    body, [*scope, name] if name else scope, module, public and not anonymous
                )
            return None, public
        if lang == "cpp" and t in ("class_specifier", "struct_specifier"):
            name = self.text(node.child_by_field_name("name"))
            body = node.child_by_field_name("body")
            if body is not None and name:
                self._cpp_class(body, [*scope, name], module, public, t == "struct_specifier")
            return None, public
        if lang == "go" and t == "type_declaration" and public:
            for spec in node.named_children:
                name = self.text(spec.child_by_field_name("name"))
                if name[:1].isupper():
                    module.public_types.add(name)
            return None, public
        if lang == "rust" and t in ("struct_item", "enum_item"):
            if self._rust_pub(node):
                module.public_types.add(self.text(node.child_by_field_name("name")))
            return None, public
        return None, public

    def _rust_pub(self, node: ts.Node) -> bool:
        """Whether a Rust item is visible outside its crate: a bare ``pub``. Restricted
        visibility (``pub(crate)``, ``pub(super)``, ``pub(self)``, ``pub(in path)``) keeps
        the item inside the crate, so it isn't public API."""
        return any(
            c.type == "visibility_modifier" and "".join(self.text(c).split()) == "pub"
            for c in node.children
        )

    def _cpp_class(
        self, body: ts.Node, scope: list[str], module: Module, public: bool, is_struct: bool
    ) -> None:
        access_public = is_struct
        header = self.path.endswith((".h", ".hh", ".hpp", ".hxx"))
        if public and header:
            module.public_types.add("::".join(scope))
        for child in body.named_children:
            if child.type == "access_specifier":
                access_public = self.text(child).strip().rstrip(":") == "public"
                continue
            self._function(child, scope, module, public and access_public, in_class=True)
            if child.type in ("class_specifier", "struct_specifier"):
                self._scope(child, scope, public and access_public, module)

    def _function(
        self,
        node: ts.Node,
        scope: list[str],
        module: Module,
        public: bool,
        in_class: bool = False,
    ) -> bool:
        lang = self.lang.name
        t = node.type
        name: str | None = None
        body: ts.Node | None = None
        params_node: ts.Node | None = None
        is_public = public
        qual_scope = list(scope)
        if lang == "go" and t in ("function_declaration", "method_declaration"):
            name = self.text(node.child_by_field_name("name"))
            params_node = node.child_by_field_name("parameters")
            body = node.child_by_field_name("body")
            if t == "method_declaration":
                rtype = _go_receiver_type(self.text(node.child_by_field_name("receiver")))
                qual_scope = [rtype] if rtype else []
            is_public = name[:1].isupper()
        elif lang == "rust" and t == "function_item":
            name = self.text(node.child_by_field_name("name"))
            params_node = node.child_by_field_name("parameters")
            body = node.child_by_field_name("body")
            is_public = public and self._rust_pub(node)
        elif lang == "typescript" and t in (
            "function_declaration",
            "generator_function_declaration",
            "method_definition",
        ):
            name = self.text(node.child_by_field_name("name"))
            params_node = node.child_by_field_name("parameters")
            body = node.child_by_field_name("body")
            if t == "method_definition":
                modifier = next(
                    (self.text(c) for c in node.children if c.type == "accessibility_modifier"),
                    "public",
                )
                is_public = public and modifier == "public" and not name.startswith("#")
            else:
                is_public = node.parent is not None and node.parent.type == "export_statement"
        elif lang == "typescript" and t == "variable_declarator":
            value = node.child_by_field_name("value")
            if value is None or value.type not in (
                "arrow_function",
                "function_expression",
                "function",
            ):
                return False
            name = self.text(node.child_by_field_name("name"))
            params_node = value.child_by_field_name("parameters")
            body = value.child_by_field_name("body")
            decl = node.parent
            is_public = bool(decl and decl.parent and decl.parent.type == "export_statement")
        elif lang == "cpp" and t in ("function_definition", "declaration", "field_declaration"):
            return self._cpp_function(node, scope, module, public, in_class)
        else:
            return False
        if not name:
            return False
        target = node.parent if lang == "typescript" and t == "variable_declarator" else node
        if (
            target is not None
            and target.parent is not None
            and target.parent.type == "export_statement"
        ):
            target = target.parent
        self._add(module.functions, node, target, name, qual_scope, params_node, body, is_public)
        return True

    def _cpp_function(
        self, node: ts.Node, scope: list[str], module: Module, public: bool, in_class: bool
    ) -> bool:
        """A C++ function definition, or a function declaration (a prototype).

        Definitions go to ``Module.functions``. A prototype is API without code: a public
        one in a header goes to ``Module.declarations`` (Breaks compares them), and other
        prototypes are left out, as are function pointers and test macros."""
        declarator = node.child_by_field_name("declarator")
        while declarator is not None and declarator.type in (
            "pointer_declarator",
            "reference_declarator",
            "init_declarator",
        ):
            declarator = declarator.child_by_field_name("declarator")
        if declarator is None or declarator.type != "function_declarator":
            return False
        prototype = node.type != "function_definition"
        inner = declarator.child_by_field_name("declarator")
        if prototype and inner is not None and inner.type == "parenthesized_declarator":
            return False  # e.g. ``void (*handler)(int);``, a variable
        full = self.text(inner)
        parts = [p for p in re.split(r"::", full) if p]
        name = parts[-1] if parts else full
        if name in _GTEST or name in _CATCH:
            return True  # a test macro, not a function (see _tests)
        if not name:
            return False
        qual_scope = [*scope, *parts[:-1]]
        storage = {self.text(c) for c in node.children if c.type == "storage_class_specifier"}
        header = self.path.endswith((".h", ".hh", ".hpp", ".hxx"))
        is_public = (
            public
            and "static" not in storage
            and (header or in_class)
            and "anonymous" not in qual_scope
        )
        if not prototype:
            found = module.functions
        elif is_public and header:
            found = module.declarations
        else:
            return False
        params_node = declarator.child_by_field_name("parameters")
        body = node.child_by_field_name("body")
        self._add(found, node, node, name, qual_scope, params_node, body, is_public)
        return True

    def _add(
        self, found: list[Function], node: ts.Node, target: ts.Node | None, name: str,
        qual_scope: list[str], params_node: ts.Node | None, body: ts.Node | None, is_public: bool,
    ) -> None:  # fmt: skip
        """Append one function, described by its syntax tree parts, to ``found``."""
        params, required = self._params(params_node)
        sep = "::" if self.lang.name in ("rust", "cpp") else "."
        complexity, nesting = self._complexity(body, name) if body is not None else (0, 0)
        found.append(
            Function(
                qualname=sep.join(qual_scope + [name]),
                name=name,
                start=node.start_point[0] + 1,
                end=node.end_point[0] + 1,
                params=params,
                required=required,
                is_public=is_public,
                has_doc=self.has_doc(target) if target is not None else False,
                complexity=complexity,
                nesting=nesting,
                decorated=self._decorated(node),
            )
        )

    def _decorated(self, node: ts.Node) -> bool:
        prev = node.prev_named_sibling
        return prev is not None and prev.type in ("attribute_item", "decorator")

    def _params(self, node: ts.Node | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
        if node is None:
            return (), ()
        names: list[str] = []
        required: list[str] = []
        lang = self.lang.name
        for p in node.named_children:
            if lang == "go" and p.type in (
                "parameter_declaration",
                "variadic_parameter_declaration",
            ):
                ids = [self.text(c) for c in p.children_by_field_name("name")]
                names += ids
                required += ids
            elif lang == "rust" and p.type == "parameter":
                ident = self.text(p.child_by_field_name("pattern"))
                names.append(ident)
                required.append(ident)
            elif lang == "typescript" and p.type in ("required_parameter", "optional_parameter"):
                ident = self.text(p.child_by_field_name("pattern"))
                names.append(ident)
                if p.type == "required_parameter" and p.child_by_field_name("value") is None:
                    required.append(ident)
            elif lang == "cpp" and p.type in (
                "parameter_declaration",
                "optional_parameter_declaration",
            ):
                ident = next(
                    (self.text(n) for n in self.walk(p) if n.type == "identifier"),
                    self.text(p.child_by_field_name("type")),
                )
                names.append(ident)
                if p.type == "parameter_declaration":
                    required.append(ident)
        return tuple(names), tuple(required)

    def _cpp_overloads(self, root: ts.Node) -> dict[tuple[int, int], str]:
        """Each C++ function definition's line span mapped to its ``_overload``."""
        found: dict[tuple[int, int], str] = {}
        for node in self.walk(root):
            if node.type != "function_definition":
                continue
            declarator = node.child_by_field_name("declarator")
            while declarator is not None and declarator.type != "function_declarator":
                declarator = declarator.child_by_field_name("declarator")
            if declarator is not None:
                span = (node.start_point[0] + 1, node.end_point[0] + 1)
                found[span] = self._overload(declarator.child_by_field_name("parameters"))
        return found

    def _overload(self, params: ts.Node | None) -> str:
        """C++: what tells overloads apart, the parameter types and the function's own
        ``const``, ``volatile`` and ``&``/``&&`` qualifiers, e.g. ``(int, long) const``.
        Parameter names and default values are left out. Empty for other languages."""
        if self.lang.name != "cpp" or params is None:
            return ""
        types: list[str] = []
        for p in params.children:
            if p.type == "...":
                types.append("...")
            elif p.type in (
                "parameter_declaration",
                "optional_parameter_declaration",
                "variadic_parameter_declaration",
            ):
                types.append(self._cpp_param_type(p))
        owner = params.parent
        quals = [
            self.text(c)
            for c in (owner.children if owner is not None else [])
            if c.start_byte >= params.end_byte and c.type in ("type_qualifier", "ref_qualifier")
        ]
        return "(" + ", ".join(types) + ")" + "".join(" " + q for q in quals)

    def _cpp_param_type(self, p: ts.Node) -> str:
        """One C++ parameter without its name and default value: ``const std::string& s =
        ""`` is ``const std::string&``."""
        default = p.child_by_field_name("default_value")
        end = default.start_byte if default is not None else p.end_byte
        declarator = p.child_by_field_name("declarator")
        names = self.walk(declarator) if declarator is not None else iter(())
        name = next((n for n in names if n.type == "identifier"), None)
        if name is not None and name.end_byte <= end:
            raw = self.src[p.start_byte : name.start_byte] + self.src[name.end_byte : end]
        else:
            raw = self.src[p.start_byte : end]
        text = re.sub(r"\s+", " ", raw.decode("utf-8", errors="replace")).strip().rstrip("=")
        return re.sub(r"\s*([&*,<>:()\[\]])\s*", r"\1", text.strip())

    # cognitive complexity --------------------------------------------------------------

    def _complexity(self, body: ts.Node, fn_name: str) -> tuple[int, int]:
        total = 0
        deepest = 0
        lang = self.lang

        def first_if(node: ts.Node) -> ts.Node | None:
            if node.type in lang.if_types:
                return node
            if node.type in lang.else_types:
                kids = node.named_children
                if len(kids) == 1 and kids[0].type in lang.if_types:
                    return kids[0]
            return None

        def handle_if(node: ts.Node, nesting: int, is_elif: bool) -> None:
            nonlocal total, deepest
            total += 1 if is_elif else 1 + nesting
            deepest = max(deepest, nesting + 1)
            for name in ("condition", "consequence"):
                part = node.child_by_field_name(name)
                if part is not None:
                    visit_one(part, nesting if name == "condition" else nesting + 1)
            alternative = node.child_by_field_name("alternative")
            if alternative is None:
                return
            inner = first_if(alternative)
            if inner is not None:
                handle_if(inner, nesting, True)
            else:
                total += 1
                visit_one(alternative, nesting + 1)

        def visit(node: ts.Node, nesting: int) -> None:
            for child in node.named_children:
                visit_one(child, nesting)

        def visit_one(child: ts.Node, nesting: int) -> None:
            nonlocal total, deepest
            t = child.type
            if t in lang.if_types:
                handle_if(child, nesting, False)
            elif t in lang.branch_types:
                total += 1 + nesting
                if t in lang.nesting_types:
                    deepest = max(deepest, nesting + 1)
                visit(child, nesting + 1)
            elif t in lang.lambda_types:
                visit(child, nesting + 1)
            elif t == "try_statement":
                deepest = max(deepest, nesting + 1)
                visit(child, nesting)
            else:
                if t == "binary_expression":
                    op = next((self.text(c) for c in child.children if not c.is_named), "")
                    parent = child.parent
                    parent_op = (
                        next((self.text(c) for c in parent.children if not c.is_named), "")
                        if parent is not None and parent.type == "binary_expression"
                        else ""
                    )
                    if op in _BOOL_OPS and op != parent_op:
                        total += 1
                if t in ("call_expression", "macro_invocation"):
                    fn = child.child_by_field_name("function")
                    if fn is not None and self.text(fn).split(".")[-1].split("::")[-1] == fn_name:
                        total += 1
                visit(child, nesting)

        visit(body, 0)
        return total, deepest

    # tests -----------------------------------------------------------------------------

    def _tests(self, root: ts.Node) -> list[TestCase]:
        return {
            "go": self._go_tests,
            "rust": self._rust_tests,
            "typescript": self._ts_tests,
            "cpp": self._cpp_tests,
        }[self.lang.name](root)

    def _case(
        self, name: str, node: ts.Node, asserts: int, skipped: bool, trivial: int
    ) -> TestCase:
        return TestCase(
            name, node.start_point[0] + 1, node.end_point[0] + 1, asserts, skipped, trivial
        )

    def _go_tests(self, root: ts.Node) -> list[TestCase]:
        if not self.path.endswith("_test.go"):
            return []
        out: list[TestCase] = []
        for node in root.named_children:
            if node.type != "function_declaration":
                continue
            name = self.text(node.child_by_field_name("name"))
            if not re.match(r"^(Test|Fuzz)[A-Z_0-9]", name):
                continue
            asserts = trivial = 0
            skipped = False
            for call in self.walk(node):
                if call.type != "call_expression":
                    continue
                fn = call.child_by_field_name("function")
                if fn is None or fn.type != "selector_expression":
                    continue
                operand = self.text(fn.child_by_field_name("operand"))
                fld = self.text(fn.child_by_field_name("field"))
                if fld in ("Skip", "Skipf", "SkipNow"):
                    skipped = True
                elif fld in _GO_ASSERT_FIELDS or operand in ("assert", "require"):
                    asserts += 1
                    args = [self.text(a) for a in _kids(call.child_by_field_name("arguments"))]
                    if fld in ("True",) and args[-1:] == ["true"]:
                        trivial += 1
                    elif fld in ("Equal", "EqualValues") and len(args) >= 3 and args[1] == args[2]:
                        trivial += 1
            out.append(self._case(name, node, asserts, skipped, trivial))
        return out

    def _rust_tests(self, root: ts.Node) -> list[TestCase]:
        out: list[TestCase] = []
        for node in self.walk(root):
            if node.type != "function_item":
                continue
            attrs: list[str] = []
            prev = node.prev_named_sibling
            while prev is not None and prev.type == "attribute_item":
                attrs.append(self.text(prev))
                prev = prev.prev_named_sibling
            if not any(re.search(r"#\[\s*(\w+::)?test\b|#\[\s*rstest\b", a) for a in attrs):
                continue
            skipped = any(re.search(r"#\[\s*ignore\b", a) for a in attrs) or self._rust_cfg_off(
                node
            )
            asserts = trivial = 0
            for sub in self.walk(node):
                if sub.type == "macro_invocation":
                    macro = self.text(sub.child_by_field_name("macro"))
                    if _RUST_ASSERT.match(macro):
                        asserts += 1
                        body = self.text(sub).split("!", 1)[-1].strip("()[]{} ;")
                        if macro == "assert" and body == "true":
                            trivial += 1
                        elif macro == "assert_eq":
                            left, _, right = body.partition(",")
                            if left.strip() and left.strip() == right.strip():
                                trivial += 1
            if any("should_panic" in a for a in attrs):
                asserts += 1
            name = self.text(node.child_by_field_name("name"))
            out.append(self._case(name, node, asserts, skipped, trivial))
        return out

    def _rust_cfg_off(self, node: ts.Node) -> bool:
        """Inside a module compiled out by ``#[cfg(any())]`` or ``#[cfg(FALSE)]``."""
        parent = node.parent
        while parent is not None:
            if parent.type == "mod_item" or parent.type == "declaration_list":
                target = parent if parent.type == "mod_item" else parent.parent
                prev = target.prev_named_sibling if target is not None else None
                while prev is not None and prev.type == "attribute_item":
                    if re.search(r"cfg\(\s*(any\(\s*\)|FALSE|false|never)\s*\)", self.text(prev)):
                        return True
                    prev = prev.prev_named_sibling
            parent = parent.parent
        return False

    def _ts_tests(self, root: ts.Node) -> list[TestCase]:
        out: list[TestCase] = []

        def callee(call: ts.Node) -> tuple[str, list[str]]:
            fn = call.child_by_field_name("function")
            chain: list[str] = []
            while fn is not None:
                if fn.type == "member_expression":
                    chain.insert(0, self.text(fn.child_by_field_name("property")))
                    fn = fn.child_by_field_name("object")
                elif fn.type == "call_expression":  # it.each([...])("name", fn)
                    fn = fn.child_by_field_name("function")
                else:
                    chain.insert(0, self.text(fn))
                    break
            return (chain[0] if chain else ""), chain[1:]

        def title(call: ts.Node) -> str:
            args = call.child_by_field_name("arguments")
            first = args.named_children[0] if args is not None and args.named_children else None
            return self.text(first).strip("'\"`") if first is not None else "?"

        def visit(node: ts.Node, prefix: str, suite_skipped: bool) -> None:
            for child in node.named_children:
                if child.type == "call_expression":
                    base, mods = callee(child)
                    if base in _TS_SUITES:
                        skipped = suite_skipped or base.startswith("x") or "skip" in mods
                        visit(child, f"{prefix}{title(child)} › ", skipped)
                        continue
                    if base in _TS_TEST_FUNCS:
                        skipped = (
                            suite_skipped
                            or base.startswith("x")
                            or any(m in ("skip", "todo") for m in mods)
                        )
                        asserts, trivial = self._ts_asserts(child)
                        out.append(
                            self._case(prefix + title(child), child, asserts, skipped, trivial)
                        )
                        continue
                visit(child, prefix, suite_skipped)

        visit(root, "", False)
        return out

    def _ts_asserts(self, node: ts.Node) -> tuple[int, int]:
        asserts = trivial = 0
        for sub in self.walk(node):
            if sub.type != "call_expression":
                continue
            fn = sub.child_by_field_name("function")
            text = self.text(fn)
            if fn is not None and fn.type == "identifier" and text in ("expect", "assert"):
                asserts += 1
                arg = self.text(sub.child_by_field_name("arguments")).strip("() ")
                parent = sub.parent
                outer = parent.parent if parent is not None else None
                matcher_args = (
                    self.text(outer.child_by_field_name("arguments")).strip("() ")
                    if outer is not None and outer.type == "call_expression"
                    else None
                )
                if text == "assert" and arg == "true":
                    trivial += 1
                elif (
                    matcher_args is not None
                    and arg
                    and arg == matcher_args
                    and (
                        re.fullmatch(
                            r"true|false|null|undefined|-?\d+(\.\d+)?|'[^']*'|\"[^\"]*\"", arg
                        )
                    )
                ):
                    trivial += 1
                elif (
                    matcher_args == ""
                    and arg == "true"
                    and self.text(parent).endswith((".toBeTruthy", ".toBeDefined"))
                ):
                    trivial += 1
            elif fn is not None and fn.type == "member_expression" and text.startswith("assert."):
                asserts += 1
        return asserts, trivial

    def _cpp_tests(self, root: ts.Node) -> list[TestCase]:
        out: list[TestCase] = []
        for node in self.walk(root):
            if node.type != "function_definition":
                continue
            declarator = node.child_by_field_name("declarator")
            if declarator is None or declarator.type != "function_declarator":
                continue
            macro = self.text(declarator.child_by_field_name("declarator"))
            if macro not in _GTEST and macro not in _CATCH:
                continue
            raw = self.text(declarator.child_by_field_name("parameters")).strip("() ")
            if macro in _CATCH:
                names = re.findall(r'"((?:[^"\\]|\\.)*)"', raw)
                name = names[0] if names else raw
                tags = names[1] if len(names) > 1 else ""
                skipped = "[.]" in tags or "[!" in tags and "mayfail" in tags
            else:
                parts = [p.strip() for p in raw.split(",")]
                name = ".".join(parts[:2])
                skipped = any(p.startswith("DISABLED_") for p in parts[:2])
            asserts = trivial = 0
            body = node.child_by_field_name("body")
            for sub in self.walk(body) if body is not None else iter(()):
                if sub.type != "call_expression":
                    continue
                fn = self.text(sub.child_by_field_name("function"))
                args = [self.text(a) for a in _kids(sub.child_by_field_name("arguments"))]
                if fn in ("GTEST_SKIP", "SKIP"):
                    skipped = True
                elif _CPP_ASSERT.match(fn):
                    asserts += 1
                    if fn.endswith(("_TRUE", "REQUIRE", "CHECK")) and args == ["true"]:
                        trivial += 1
                    elif fn.endswith("_EQ") and len(args) == 2 and args[0] == args[1]:
                        trivial += 1
            out.append(self._case(name, node, asserts, skipped, trivial))
        return out

    # imports ---------------------------------------------------------------------------

    def _imports(self, root: ts.Node) -> set[str]:
        found: set[str] = set()
        lang = self.lang.name
        for node in self.walk(root):
            t = node.type
            if lang == "go" and t == "import_spec":
                found.add(self.text(node.child_by_field_name("path")).strip('"`'))
            elif lang == "rust" and t == "use_declaration":
                found.add(self.text(node.child_by_field_name("argument")).split("{")[0].rstrip(":"))
            elif lang == "rust" and t == "mod_item" and node.child_by_field_name("body") is None:
                found.add("mod:" + self.text(node.child_by_field_name("name")))
            elif lang == "typescript" and t in ("import_statement", "export_statement"):
                source = node.child_by_field_name("source")
                if source is not None:
                    found.add(self.text(source).strip("'\"`"))
            elif lang == "typescript" and t == "call_expression":
                fn = self.text(node.child_by_field_name("function"))
                if fn in ("require", "import"):
                    args = node.child_by_field_name("arguments")
                    if args is not None and args.named_children:
                        found.add(self.text(args.named_children[0]).strip("'\"`"))
            elif lang == "cpp" and t == "preproc_include":
                path = self.text(node.child_by_field_name("path"))
                found.add(path.strip('"') if path.startswith('"') else path)
        return found
