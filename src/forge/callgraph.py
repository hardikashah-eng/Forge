"""A resolved Python call and reference graph, and the blast radius of a change.

Nodes are the units Forge's Risk dimension scores: top-level functions, classes, methods
(``Class.method``), one node per name a module-level assignment defines (``LIMIT = 3``,
``TABLE = {...}``), and one ``<module>`` node per module for the rest of its module-level
code. An edge
points from the unit that uses a name to the unit the name resolves to. Names are
resolved through the module's own definitions and its imports (relative ones included,
re-exports followed), ``self.`` and ``cls.`` inside a class (base classes followed), and
``Class.method``. A call ``obj.method()`` on a receiver that can't be resolved links to
the one method of that name in the repository, if there is exactly one and the name
isn't one the standard library also uses (``COMMON_METHODS``); otherwise it is counted
as ambiguous and left out.

Everything is read from the exported trees, never by running code, and every listing is
sorted, so the same two revisions always give the same graph.

What it measures (``metrics``):

* ``callers``: other non-test files with a unit that uses this one directly;
* ``reach``: other non-test files with a unit that reaches this one through any chain of
  uses (its blast radius);
* ``calls``: non-test units this one uses directly (its fan-out);
* ``tests``: test files with a unit that reaches this one.

See docs/call-graph.md. Nothing here is scored by a built-in dimension; the ``call_graph``
collector lets a reviewed custom dimension use it.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from forge import pyast

if TYPE_CHECKING:
    from forge.context import Context

MAX_FILES = 5_000  # larger trees aren't graphed (reported as not measured)
MODULE = "<module>"

# Methods of builtin and standard-library types (str, dict, list, set, Path, re.Match,
# Counter, deque, Popen, ArgumentParser, ...) plus pydantic's: a call to one of these on an
# unknown receiver is far more often the library's than a same-named method here. Fixed
# here, not read from dir(), so the graph doesn't change with the Python version.
COMMON_METHODS = frozenset(
    """
absolute add add_argument add_argument_group add_mutually_exclusive_group add_subparsers
anchor append appendleft as_integer_ratio as_posix as_uri bit_count bit_length buffer
capitalize casefold center check check_returncode chmod clear close closed communicate
conjugate convert_arg_line_to_args copy count cwd decode default_factory denominator detach
difference difference_update discard drive dump elements encode encoding end endpos endswith
error errors exists exit expand expandtabs expanduser extend extendleft fileno find findall
finditer flags flush format format_help format_map format_usage from_bytes from_uri fromhex
fromkeys full_match fullmatch get get_default getvalue glob group groupdict groupindex
groups hardlink_to hex home imag index insert intersection intersection_update is_absolute
is_block_device is_char_device is_dir is_fifo is_file is_integer is_junction is_mount
is_relative_to is_reserved is_socket is_symlink isalnum isalpha isascii isatty isdecimal
isdigit isdisjoint isidentifier islower isnumeric isprintable isspace issubset issuperset
istitle isupper items iterdir join joinpath keys kill lastgroup lastindex lchmod
line_buffering ljust load lower lstat lstrip maketrans match maxlen mkdir model_copy
model_dump model_dump_json model_validate model_validate_json most_common move_to_end name
newlines numerator open owner parent parents parse parse_args parse_intermixed_args
parse_known_args parse_known_intermixed_args parser partition parts path pattern poll pop
popitem popleft pos print_help print_usage raw_decode re read read_bytes read_text readable
readline readlines readlink real reconfigure register regs relative_to remove removeprefix
removesuffix rename replace resolve result reverse rfind rglob rindex rjust rmdir root
rotate rpartition rsplit rstrip run samefile save scanner search seek seekable send
send_signal set_defaults setdefault sort span split splitlines start startswith stat stem
string strip sub subn subtract suffix suffixes swapcase symlink_to symmetric_difference
symmetric_difference_update tell terminate text title to_bytes total touch translate
truncate union universal_newlines unlink update upper value values wait walk with_name
with_segments with_stem with_suffix writable write write_bytes write_text write_through
writelines zfill
""".split()
)


class TooLarge(Exception):
    """The tree has more Python files than ``MAX_FILES``."""


@dataclass(frozen=True)
class Unit:
    id: str  # "module:qualname"
    path: str
    start: int
    end: int
    test: bool

    @property
    def module(self) -> str:
        return self.id.partition(":")[0]

    @property
    def name(self) -> str:
        return self.id.partition(":")[2]


@dataclass
class Graph:
    units: dict[str, Unit] = field(default_factory=dict)
    edges: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    ambiguous: int = 0  # obj.method() calls that more than one method could answer
    _by_path: dict[str, list[Unit]] = field(default_factory=lambda: defaultdict(list))
    _reverse: dict[str, set[str]] | None = None

    def add_unit(self, unit: Unit) -> None:
        self.units[unit.id] = unit
        self._by_path[unit.path].append(unit)

    def unit_at(self, path: str, line: int) -> Unit | None:
        """The innermost unit holding ``line`` of ``path`` (a method before its class), or
        the file's ``<module>`` unit for a line outside every function and class."""
        best: Unit | None = None
        for u in self._by_path.get(path, ()):
            if u.name != MODULE and u.start <= line <= u.end:
                if best is None or u.start >= best.start:
                    best = u
        if best is not None:
            return best
        return next((u for u in self._by_path.get(path, ()) if u.name == MODULE), None)

    def callers_of(self, unit_id: str) -> set[str]:
        if self._reverse is None:
            rev: dict[str, set[str]] = defaultdict(set)
            for src, dsts in self.edges.items():
                for dst in dsts:
                    rev[dst].add(src)
            self._reverse = rev
        return self._reverse.get(unit_id, set())

    def ancestors(self, unit_id: str) -> set[str]:
        """Every unit that reaches ``unit_id`` through a chain of uses (cycles are fine)."""
        seen: set[str] = set()
        stack = [unit_id]
        while stack:
            for caller in self.callers_of(stack.pop()):
                if caller not in seen:
                    seen.add(caller)
                    stack.append(caller)
        seen.discard(unit_id)
        return seen

    def module_edges(self) -> set[tuple[str, str]]:
        """(user module, used module) for every edge between two non-test modules."""
        out: set[tuple[str, str]] = set()
        for src, dsts in self.edges.items():
            a = self.units[src]
            if a.test:
                continue
            for dst in dsts:
                b = self.units[dst]
                if not b.test and a.module != b.module:
                    out.add((a.module, b.module))
        return out


class UnitMetrics(BaseModel):
    callers: int
    reach: int
    calls: int
    tests: int


def metrics(g: Graph, unit_id: str) -> UnitMetrics:
    unit = g.units[unit_id]

    def files(ids: Iterable[str]) -> set[str]:
        return {g.units[i].path for i in ids if not g.units[i].test} - {unit.path}

    return UnitMetrics(
        callers=len(files(g.callers_of(unit_id))),
        reach=len(files(g.ancestors(unit_id))),
        calls=sum(1 for c in g.edges.get(unit_id, ()) if not g.units[c].test),
        tests=len({g.units[i].path for i in g.ancestors(unit_id) if g.units[i].test}),
    )


# --- building ---------------------------------------------------------------------------


class _Module:
    def __init__(self, name: str, tree: ast.Module, is_package: bool) -> None:
        self.name = name
        self.tree = tree
        self.package = name if is_package else name.rpartition(".")[0]
        self.defs: dict[str, str] = {}  # top-level name -> unit id
        self.classes: dict[str, dict[str, str]] = {}  # class -> method -> unit id
        self.bases: dict[str, list[ast.expr]] = {}
        self.imports: dict[str, tuple[str, str | None]] = {}  # alias -> (module, symbol)
        self.state: set[str] = set()  # other names set at module level (augmented, ...)
        self.assigned: dict[int, list[str]] = {}  # id(statement) -> the units it defines


_Functions = (ast.FunctionDef, ast.AsyncFunctionDef)


def build(tree: Path, is_test: Callable[[str], bool]) -> Graph:
    """The graph of every Python file under ``tree``. Files that don't parse are left out.
    Raises ``TooLarge`` past ``MAX_FILES`` files."""
    paths = pyast.python_files(tree)
    if len(paths) > MAX_FILES:
        raise TooLarge(f"{len(paths)} Python files (graphs stop at {MAX_FILES})")
    g = Graph()
    mods: dict[str, _Module] = {}
    for file in paths:
        rel = file.relative_to(tree).as_posix()
        parsed = pyast.parse(file.read_text(encoding="utf-8", errors="replace"))
        name = pyast.module_name(rel)
        if parsed is None or not name or name in mods:
            continue
        mods[name] = _index(g, _Module(name, parsed, rel.endswith("__init__.py")), rel,
                            is_test(rel))  # fmt: skip
    resolver = _Resolver(g, mods)
    for mod in sorted(mods):
        resolver.link(mods[mod])
    return g


def _index(g: Graph, m: _Module, path: str, test: bool) -> _Module:
    def add(uid: str, node: ast.stmt) -> None:
        g.add_unit(Unit(uid, path, node.lineno, node.end_lineno or node.lineno, test))

    g.add_unit(Unit(f"{m.name}:{MODULE}", path, 1, 1, test))
    for node in m.tree.body:
        if isinstance(node, (*_Functions, ast.ClassDef)):
            m.defs[node.name] = f"{m.name}:{node.name}"
            add(m.defs[node.name], node)
        if isinstance(node, ast.ClassDef):
            _index_class(m, node, add)
    for stmt in m.tree.body:
        if isinstance(stmt, ast.Assign | ast.AnnAssign | ast.AugAssign):
            _index_assignment(m, stmt, add)
    for imp in ast.walk(m.tree):
        if isinstance(imp, ast.Import | ast.ImportFrom):
            _index_import(m, imp)
    return m


def _index_class(m: _Module, node: ast.ClassDef, add: Callable[[str, ast.stmt], None]) -> None:
    m.classes[node.name] = {}
    m.bases[node.name] = node.bases
    for item in node.body:
        if isinstance(item, _Functions):
            m.classes[node.name][item.name] = f"{m.name}:{node.name}.{item.name}"
            add(m.classes[node.name][item.name], item)


def _index_assignment(m: _Module, stmt: ast.Assign | ast.AnnAssign | ast.AugAssign,
                      add: Callable[[str, ast.stmt], None]) -> None:  # fmt: skip
    """Each name a module-level assignment defines is a unit: ``CONST``, ``TABLE = {...}``.
    A name only rebound (``X += 1``) or only annotated is module state."""
    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
    names = [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)]
    if isinstance(stmt, ast.AugAssign) or stmt.value is None:
        m.state |= set(names)
        return
    fresh = [n for n in dict.fromkeys(names) if n not in m.defs]
    for name in fresh:
        m.defs[name] = f"{m.name}:{name}"
        add(m.defs[name], stmt)
    m.assigned[id(stmt)] = [m.defs[n] for n in fresh]


def _index_import(m: _Module, imp: ast.Import | ast.ImportFrom) -> None:
    if isinstance(imp, ast.Import):
        for alias in imp.names:
            top = alias.name.split(".")[0]
            m.imports[alias.asname or top] = (alias.name if alias.asname else top, None)
        return
    base = pyast._relative_base(m.package, imp.level, imp.module) if imp.level else imp.module
    for alias in imp.names:
        if base and alias.name != "*":
            m.imports[alias.asname or alias.name] = (base, alias.name)


class _Resolver:
    def __init__(self, g: Graph, mods: dict[str, _Module]) -> None:
        self.g = g
        self.mods = mods
        owners: dict[str, set[str]] = defaultdict(set)
        for m in mods.values():
            for methods in m.classes.values():
                for meth, uid in methods.items():
                    owners[meth].add(uid)
        self.method_owners = owners

    def symbol(self, mod: str, name: str, depth: int = 0) -> str | None:
        """``name`` as defined in, or re-exported by, module ``mod``."""
        if f"{mod}.{name}" in self.mods:  # `from pkg import submodule`
            return f"{mod}.{name}:{MODULE}"
        m = self.mods.get(mod)
        if m is None or depth > 8:
            return None
        if name in m.defs:
            return m.defs[name]
        if name in m.imports:
            return self._imported(*m.imports[name], depth=depth + 1)
        return f"{mod}:{MODULE}"  # module-level state (a constant, a table)

    def _imported(self, mod: str, name: str | None, depth: int = 0) -> str | None:
        if name is None:
            return f"{mod}:{MODULE}" if mod in self.mods else None
        return self.symbol(mod, name, depth)

    def method(self, class_id: str, meth: str, depth: int = 0) -> str | None:
        mod, _, cls = class_id.partition(":")
        m = self.mods.get(mod)
        if m is None or cls not in m.classes or depth > 8:
            return None
        if meth in m.classes[cls]:
            return m.classes[cls][meth]
        for base in m.bases.get(cls, []):
            base_id = self.expr(m, base, None)
            if base_id is not None:
                found = self.method(base_id, meth, depth + 1)
                if found is not None:
                    return found
        return None

    def expr(self, m: _Module, node: ast.expr, cls: str | None) -> str | None:
        if isinstance(node, ast.Name):
            if node.id in m.defs:
                return m.defs[node.id]
            if node.id in m.imports:
                return self._imported(*m.imports[node.id])
            if node.id in m.state:
                return f"{m.name}:{MODULE}"
            return None
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id in ("self", "cls") and cls:
                return self.method(f"{m.name}:{cls}", node.attr)
            base = self.expr(m, node.value, cls)
            if base is None:
                return None
            base_mod, _, base_name = base.partition(":")
            if base_name == MODULE:
                return self.symbol(base_mod, node.attr)
            if "." not in base_name:  # a class
                return self.method(base, node.attr)
        return None

    def link(self, m: _Module) -> None:
        here = f"{m.name}:{MODULE}"
        for node in m.tree.body:
            if isinstance(node, _Functions):
                self._uses(m, [*node.body, *node.args.defaults], m.defs[node.name], None)
                self._uses(m, node.decorator_list, here, None)
            elif isinstance(node, ast.ClassDef):
                class_id = m.defs[node.name]
                for item in node.body:
                    if isinstance(item, _Functions):
                        self._uses(m, [*item.body, *item.args.defaults],
                                   m.classes[node.name][item.name], node.name)  # fmt: skip
                        self._uses(m, item.decorator_list, class_id, node.name)
                    else:
                        self._uses(m, [item], class_id, node.name)
                self._uses(m, [*node.bases, *node.decorator_list], here, None)
            elif m.assigned.get(id(node)):
                for unit in m.assigned[id(node)]:
                    self._uses(m, [node], unit, None)
            else:
                self._uses(m, [node], here, None)

    def _uses(self, m: _Module, nodes: Sequence[ast.AST], src: str,
              cls: str | None) -> None:  # fmt: skip
        for top in nodes:
            called = {id(n.func) for n in ast.walk(top) if isinstance(n, ast.Call)}
            covered: set[int] = set()  # `mod` in a resolved `mod.f`: one use, of f
            for node in ast.walk(top):  # breadth first: an attribute before its value
                if isinstance(node, ast.Name | ast.Attribute):
                    dst = self._use(m, node, cls, called, covered)
                    if dst is not None and dst != src and dst in self.g.units:
                        self.g.edges[src].add(dst)

    def _use(self, m: _Module, node: ast.Name | ast.Attribute, cls: str | None,
             called: set[int], covered: set[int]) -> str | None:  # fmt: skip
        """The unit one name or attribute load resolves to, if any."""
        if id(node) in covered or not isinstance(node.ctx, ast.Load):
            if isinstance(node, ast.Attribute):
                covered.add(id(node.value))
            return None
        dst = self.expr(m, node, cls)
        if isinstance(node, ast.Name):
            return dst
        if dst is None and id(node) in called:
            dst = self._unique_method(node.attr)
        if dst is not None:
            covered.add(id(node.value))
        return dst

    def _unique_method(self, name: str) -> str | None:
        if name in COMMON_METHODS or name.startswith("__"):
            return None
        owners = self.method_owners.get(name, set())
        if len(owners) == 1:
            return next(iter(owners))
        if owners:
            self.g.ambiguous += 1
        return None


# --- the blast radius of a change -------------------------------------------------------


class TouchedUnit(BaseModel):
    path: str
    unit: str  # qualname, or "<module>" for module-level code
    lines: int  # lines of the unit the change adds, modifies or removes
    removed: bool = False  # the unit is gone at the head (measured at the base)
    callers: int
    reach: int
    calls: int
    tests: int


class BlastRadius(BaseModel):
    """What the changed Python code is connected to. Shown, never scored, never gating,
    and not part of the scorecard's fingerprint."""

    units: list[TouchedUnit] = Field(default_factory=list)
    new_edges: list[str] = Field(default_factory=list)  # "a.mod -> b.mod"
    ambiguous_calls: int = 0
    note: str = ""

    @property
    def widest(self) -> TouchedUnit | None:
        return max(self.units, key=lambda u: (u.reach, u.callers, u.path, u.unit), default=None)


def touched(head: Graph, base: Graph, changes: dict[str, tuple[set[int], set[int]]]) -> list[
        TouchedUnit]:  # fmt: skip
    """The units ``changes`` touch (path -> added head lines, removed base lines), measured in
    the head graph, or in the base graph when the unit no longer exists."""
    lines: dict[str, int] = defaultdict(int)
    for path, (added, removed) in changes.items():
        for graph, numbers in ((head, added), (base, removed)):
            for n in numbers:
                u = graph.unit_at(path, n)
                if u is not None and not u.test:
                    lines[u.id] += 1
    out: list[TouchedUnit] = []
    for uid in sorted(lines):
        graph = head if uid in head.units else base
        m = metrics(graph, uid)
        u = graph.units[uid]
        out.append(TouchedUnit(path=u.path, unit=u.name, lines=lines[uid],
                               removed=graph is base, **m.model_dump()))  # fmt: skip
    return out


def new_module_edges(head: Graph, base: Graph) -> list[str]:
    """Dependencies between two modules that the head has and the base didn't, between
    modules that both exist at the base (a new module's edges are expected)."""
    known = {u.module for u in base.units.values()}
    fresh = head.module_edges() - base.module_edges()
    return sorted(f"{a} -> {b}" for a, b in fresh if a in known and b in known)


# --- a scoring context ------------------------------------------------------------------


def _graphs(ctx: Context) -> tuple[Graph, Graph]:
    """(head, base) graphs, built once per scoring run. Raises ``TooLarge``."""
    from forge.dimensions import _langs

    if "callgraph" not in ctx.cache:

        def is_test(path: str) -> bool:
            return ctx.is_test(path) or _langs.is_test_file(ctx, path)

        ctx.cache["callgraph"] = (build(ctx.head_tree, is_test), build(ctx.base_tree, is_test))
    graphs: tuple[Graph, Graph] = ctx.cache["callgraph"]
    return graphs


def python_changes(ctx: Context, paths: Iterable[str] | None = None) -> dict[
        str, tuple[set[int], set[int]]]:  # fmt: skip
    """Line changes of the changed or deleted ``.py`` files (or of ``paths``)."""
    wanted = sorted(set(ctx.changed + ctx.deleted) if paths is None else set(paths))
    return {p: ctx.line_changes(p) for p in wanted if p.endswith(".py")}


def blast_radius(ctx: Context) -> BlastRadius:
    """The blast radius of the change, for the scorecard. Never raises for a tree it can't
    graph; it says so in ``note`` instead."""
    changes = python_changes(ctx)
    others = sorted(p for p in set(ctx.changed) - set(changes) if ctx.language_of(p))
    note = f"{len(others)} changed non-Python code file(s) not graphed" if others else ""
    if not changes:
        return BlastRadius(note=note or "no Python code changed")
    try:
        head, base = _graphs(ctx)
    except TooLarge as exc:
        return BlastRadius(note=f"not measured: {exc}")
    return BlastRadius(units=touched(head, base, changes),
                       new_edges=new_module_edges(head, base),
                       ambiguous_calls=head.ambiguous, note=note)  # fmt: skip
