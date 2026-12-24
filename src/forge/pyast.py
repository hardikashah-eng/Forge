"""Python syntax-tree helpers shared by the scorecard dimensions. Pure and deterministic."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class FunctionInfo:
    qualname: str
    name: str
    start: int
    end: int
    node: FunctionNode
    params: tuple[str, ...]
    required: tuple[str, ...]
    is_method: bool
    has_doc: bool

    @property
    def is_public(self) -> bool:
        return not any(part.startswith("_") for part in self.qualname.split("."))

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    def touches(self, lines: set[int]) -> bool:
        return any(self.start <= line <= self.end for line in lines)


def python_files(tree: Path) -> list[Path]:
    """Every ``*.py`` file under ``tree`` that can be read, in path order.

    ``rglob("*.py")`` also yields a directory named ``x.py`` (a vendored project) and a
    committed symlink to a directory or to nothing; reading one raised and stopped the
    whole score. Those are left out. A symlink to a file in the tree is read as before.
    """
    return sorted(p for p in tree.rglob("*.py") if p.is_file())


def parse(text: str | None) -> ast.Module | None:
    if text is None:
        return None
    try:
        return ast.parse(text.removeprefix("\ufeff"))  # a UTF-8 BOM, as CPython itself allows
    except (SyntaxError, ValueError):
        return None


def _params(node: FunctionNode, is_method: bool) -> tuple[tuple[str, ...], tuple[str, ...]]:
    args = node.args
    positional = [a.arg for a in [*args.posonlyargs, *args.args]]
    if is_method and positional and positional[0] in ("self", "cls"):
        positional = positional[1:]
    n_defaults = len(args.defaults)
    required = positional[: len(positional) - n_defaults] if n_defaults else list(positional)
    kwonly = [a.arg for a in args.kwonlyargs]
    required += [a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is None]
    return tuple(positional + kwonly), tuple(required)


def _blocks(node: ast.stmt) -> list[list[ast.stmt]]:
    """The statement blocks of a compound statement that isn't a ``def`` or ``class``.

    ``if``, ``try``, ``with``, loops and ``match`` don't open a scope, so a function defined
    in one at module or class level (``try: import x`` / ``except ImportError: def f``,
    ``if TYPE_CHECKING:``, ``if sys.version_info >= ...:``) belongs to that module or class.
    """
    if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While)):
        return [node.body, node.orelse]
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return [node.body]
    if isinstance(node, (ast.Try, ast.TryStar)):
        return [node.body, *(h.body for h in node.handlers), node.orelse, node.finalbody]
    if isinstance(node, ast.Match):
        return [case.body for case in node.cases]
    return []


def functions(tree: ast.Module) -> list[FunctionInfo]:
    """Module-level functions and methods of module-level classes (nested ones included),
    also those defined inside a module- or class-level ``if``, ``try``, ``with``, loop or
    ``match``, in source order."""
    found: list[FunctionInfo] = []

    def visit(body: list[ast.stmt], prefix: str, in_class: bool) -> None:
        for node in body:
            for block in _blocks(node):
                visit(block, prefix, in_class)
            if isinstance(node, ast.ClassDef):
                visit(node.body, f"{prefix}{node.name}.", True)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                params, required = _params(node, in_class)
                found.append(
                    FunctionInfo(
                        qualname=prefix + node.name,
                        name=node.name,
                        start=node.lineno,
                        end=node.end_lineno or node.lineno,
                        node=node,
                        params=params,
                        required=required,
                        is_method=in_class,
                        has_doc=ast.get_docstring(node) is not None,
                    )
                )

    visit(tree.body, "", False)
    return found


_ACCESSORS = ("getter", "setter", "deleter")


def _decorator_name(dec: ast.expr) -> tuple[str, str]:
    """``("setter", "x")`` for ``@x.setter``, ``("overload", "")`` for ``@overload``."""
    if isinstance(dec, ast.Name):
        return dec.id, ""
    if isinstance(dec, ast.Attribute):
        return dec.attr, dec.value.id if isinstance(dec.value, ast.Name) else ""
    return "", ""


def _variant(fn: FunctionInfo) -> str:
    """``setter``/``getter``/``deleter`` for ``@x.setter`` and the like, ``overload`` for an
    ``@overload`` stub, ``""`` for any other function."""
    for dec in fn.node.decorator_list:
        name, owner = _decorator_name(dec)
        if name == "overload" or (name in _ACCESSORS and owner == fn.name):
            return name
    return ""


def keyed(fns: list[FunctionInfo]) -> dict[str, FunctionInfo]:
    """``fns`` by a key that tells same-named functions apart, in source order.

    Several functions can share a qualified name: a property's getter, setter and deleter,
    ``@overload`` stubs and their implementation, a function defined twice. A plain dict by
    qualified name would keep only the last. Here the first plain function keeps its qualified
    name as its key (so a name defined once is keyed exactly as before), an accessor or stub
    adds its kind (``x@setter``, ``f@overload``), and each repeat of a key adds its occurrence
    (``f#2``, ``f@overload#2``). Neither ``@`` nor ``#`` can occur in a qualified name.
    """
    out: dict[str, FunctionInfo] = {}
    seen: dict[str, int] = {}
    for fn in fns:
        variant = _variant(fn)
        base = f"{fn.qualname}@{variant}" if variant else fn.qualname
        seen[base] = seen.get(base, 0) + 1
        out[base if seen[base] == 1 else f"{base}#{seen[base]}"] = fn
    return out


def public_symbols(tree: ast.Module) -> dict[str, ast.stmt]:
    """Public module-level functions, classes and their public methods, by qualified name."""
    out: dict[str, ast.stmt] = {}
    # Guarded definitions count too (``try``/``except ImportError``, ``if TYPE_CHECKING``,
    # ``if sys.version_info``): see ``_bound_here``. A name defined twice keeps the last.
    for node in _bound_here(tree.body):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name.startswith("_"):
                continue
            out[node.name] = node
            if isinstance(node, ast.ClassDef):
                for item in _bound_here(node.body):
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                        not item.name.startswith("_")
                    ):
                        out[f"{node.name}.{item.name}"] = item
    return out


_MAIN_GUARDS = frozenset({"__name__ == '__main__'", "'__main__' == __name__"})


def _bound_here(body: list[ast.stmt]) -> list[ast.stmt]:
    """``body``'s statements and, in source order, those inside its ``if``, ``try``, ``with``,
    loops and ``match``, at any depth.

    Those statements don't open a scope, so a ``def`` or ``class`` in one binds its name in
    the module or class that ``body`` belongs to. The body of ``if __name__ == "__main__":``
    is left out (it doesn't run on import); its ``else:`` is kept.
    """
    out: list[ast.stmt] = []
    for node in body:
        out.append(node)
        for block in _guarded_blocks(node):
            out.extend(_bound_here(block))
    return out


def _guarded_blocks(node: ast.stmt) -> list[list[ast.stmt]]:
    """The statement blocks of a compound statement that doesn't open a scope."""
    if isinstance(node, ast.If):
        main = ast.unparse(node.test) in _MAIN_GUARDS
        return [node.orelse] if main else [node.body, node.orelse]
    if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
        return [node.body, node.orelse]
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return [node.body]
    if isinstance(node, (ast.Try, ast.TryStar)):
        return [node.body, *(h.body for h in node.handlers), node.orelse, node.finalbody]
    if isinstance(node, ast.Match):
        return [case.body for case in node.cases]
    return []


def module_name(path: str) -> str:
    """``src/pkg/mod.py`` -> ``pkg.mod``; ``pkg/__init__.py`` -> ``pkg``."""
    parts = path.removesuffix(".py").split("/")
    if parts and parts[0] in ("src", "lib"):
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def imports(tree: ast.Module, module: str, is_package: bool = False) -> set[str]:
    """Absolute names of modules imported by ``module`` (relative imports resolved)."""
    package = module if is_package else module.rpartition(".")[0]
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = _relative_base(package, node.level, node.module)
            else:
                base = node.module or ""
            if base:
                found.add(base)
                found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def _relative_base(package: str, level: int, name: str | None) -> str:
    """The module that ``from <level dots><name> import ...`` names from inside ``package``.

    One dot is ``package`` itself and each further dot climbs one package. The repository's
    top counts as one level above the outermost package (a repository can itself be a
    package), so ``level`` may be one more than ``package``'s depth. An import that climbs
    higher names nothing in the repository: ``""``. Slicing past the start used to wrap
    around and resolve it to a package *inside* ``package``'s own ancestors instead.
    """
    anchor = package.split(".") if package else []
    if level > len(anchor) + 1:
        return ""
    anchor = anchor[: len(anchor) + 1 - level]
    return ".".join([*anchor, name] if name else anchor)


def names_used(tree: ast.Module) -> set[str]:
    """Every bare name and attribute name referenced (a cheap, conservative call index)."""
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
        elif isinstance(node, ast.alias):
            used.add(node.asname or node.name.split(".")[-1])
    return used


_NESTING = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith, ast.Match)


def elif_branch(node: ast.AST) -> ast.If | None:
    """The ``elif`` that continues ``node`` if it is an ``if``; None otherwise.

    The syntax tree is the same for ``elif`` and for an ``else:`` block whose only statement
    is an ``if`` (``orelse`` holds one ``If``). An ``elif`` starts in the same column as the
    ``if`` it continues; an ``if`` inside ``else:`` is indented further.
    """
    if not isinstance(node, ast.If) or len(node.orelse) != 1:
        return None
    branch = node.orelse[0]
    return branch if isinstance(branch, ast.If) and branch.col_offset == node.col_offset else None


def max_nesting(fn: FunctionNode) -> int:
    """The deepest nesting of ``if``, loops, ``try``, ``with`` and ``match`` in ``fn``.

    An ``elif`` is a branch of the ``if`` it continues, not a level inside it.
    """

    def depth(node: ast.AST, level: int) -> int:
        best = level
        elif_node = elif_branch(node)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            nested = isinstance(child, _NESTING) and child is not elif_node
            best = max(best, depth(child, level + int(nested)))
        return best

    return depth(fn, 0)


def cognitive_complexity(fn: FunctionNode) -> int:
    """Cognitive complexity, following SonarSource's definition as applied to Python.

    +1 (plus the current nesting level) for if, loops, except, match and conditional
    expressions; +1 for elif/else branches; +1 per boolean-operator sequence; +1 for
    recursion. Nested functions and lambdas raise the nesting level.
    """
    total = 0

    def visit(node: ast.AST, nesting: int) -> None:
        nonlocal total
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If):
                total += 1 + nesting
                visit_test_and_body(child, nesting)
                continue
            if isinstance(child, (ast.For, ast.AsyncFor, ast.While)):
                total += 1 + nesting
                visit(child, nesting + 1)
                continue
            if isinstance(child, ast.ExceptHandler):
                total += 1 + nesting
                visit(child, nesting + 1)
                continue
            if isinstance(child, ast.Match):
                total += 1 + nesting
                visit(child, nesting + 1)
                continue
            if isinstance(child, ast.IfExp):
                total += 1 + nesting
                visit(child, nesting)
                continue
            if isinstance(child, ast.BoolOp):
                total += 1
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                visit(child, nesting + 1)
                continue
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Name)
                and child.func.id == fn.name
            ):
                total += 1
            visit(child, nesting)

    def visit_test_and_body(node: ast.If, nesting: int) -> None:
        nonlocal total
        visit(ast.Expr(value=node.test), nesting)
        for stmt in node.body:
            visit_stmt(stmt, nesting + 1)
        current, orelse = node, node.orelse
        while orelse:
            if (branch := elif_branch(current)) is not None:  # `else: if` nests its `if`
                total += 1
                current = branch
                visit(ast.Expr(value=branch.test), nesting)
                for stmt in branch.body:
                    visit_stmt(stmt, nesting + 1)
                orelse = branch.orelse
            else:  # else
                total += 1
                for stmt in orelse:
                    visit_stmt(stmt, nesting + 1)
                orelse = []

    def visit_stmt(stmt: ast.stmt, nesting: int) -> None:
        wrapper = ast.Module(body=[stmt], type_ignores=[])
        visit(wrapper, nesting)

    for stmt in fn.body:
        visit_stmt(stmt, 0)
    return total
