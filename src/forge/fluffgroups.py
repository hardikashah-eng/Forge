"""Group a PR's added code on the syntax tree: the pieces the fluff removal test takes out.

Backlog FRG-06b. The fluff measure ([docs/design/fluff.md](../../docs/design/fluff.md))
asks, for each group of added code, whether the repo's checks still pass without it. This
module only builds the groups; it runs nothing, scores nothing and gates nothing.

A group is one of:

- ``new-unit``: a new function, method or class (decorators included, nested new units
  included) together with the added statements that call, import or otherwise name it;
- ``renamed-unit``: the same for a unit whose name is new but whose body is unchanged,
  so taking the group out puts the old name back everywhere it was changed;
- ``edit``: the other added lines inside one existing function (the innermost one);
- ``module``: the other added lines of one file, outside any function.

"Taking a group out" means reverting its lines: added lines are dropped and the base lines
a modified hunk replaced are put back. Every group is checked that way: the file without
the group must still parse. A group that doesn't is reported, never dropped.

Determinism: the grouping is a pure function of (path, base text, head text, hunks) for
each file. It uses the standard ``ast`` module of the Python running Forge (recorded as
``python``). Groups are ordered by path, then first line; their ids hash the units and
functions they hold, not line numbers, so an id survives a push that only moves lines.

Only Python is grouped so far. Other code is listed under ``not_grouped`` with the reason.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from forge import __version__, gitutil, globs, pyast, testrun

if TYPE_CHECKING:
    from forge.context import Context

Kind = Literal["new-unit", "renamed-unit", "edit", "module"]
Removal = Literal["parses", "does-not-parse"]

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_KIND_ORDER: dict[str, int] = {"new": 0, "renamed": 1, "edit": 2, "module": 3}
_DEF = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_BOM = "\ufeff"  # a UTF-8 byte order mark, as read_text keeps it at the start of a file


# ── inputs ───────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Hunk:
    """One ``-U0`` diff hunk. ``old_start`` is only meaningful when ``old_len > 0``."""

    old_start: int
    old_len: int
    new_start: int
    new_len: int

    @property
    def added(self) -> range:
        return range(self.new_start, self.new_start + self.new_len)

    @property
    def replaces(self) -> bool:
        """True when the hunk modifies lines (some base lines go, some head lines come)."""
        return self.old_len > 0 and self.new_len > 0


def parse_diff(text: str) -> list[Hunk]:
    """Hunks of one file's ``git diff -U0`` output."""
    hunks: list[Hunk] = []
    for line in text.splitlines():
        match = _HUNK.match(line)
        if match:
            hunks.append(Hunk(int(match[1]), int(match[2] or "1"), int(match[3]),
                              int(match[4] or "1")))  # fmt: skip
    return hunks


def _lines(text: str | None) -> list[str]:
    """Lines split on ``\\n`` only (as git and ``ast`` count them), ends kept."""
    if not text:
        return []
    return [line for line in re.split(r"(?<=\n)", text) if line]


def diff_hunks(before: str | None, after: str | None) -> list[Hunk]:
    """Hunks between two texts, for callers without a git diff (fixtures, previews)."""
    matcher = difflib.SequenceMatcher(None, _lines(before), _lines(after), autojunk=False)
    return [
        Hunk(i1 + 1, i2 - i1, j1 + 1, j2 - j1)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    ]


@dataclass(frozen=True)
class FileChange:
    """One changed file: its base and head text and the diff between them."""

    path: str
    before: str | None  # None: the file is new
    after: str | None  # None: the file was deleted
    hunks: tuple[Hunk, ...]
    language: str | None = "python"

    @classmethod
    def of(cls, path: str, before: str | None, after: str | None,
           language: str | None = "python") -> FileChange:  # fmt: skip
        """A change whose hunks are computed from the two texts."""
        return cls(path, before, after, tuple(diff_hunks(before, after)), language)

    @property
    def added(self) -> set[int]:
        return {line for hunk in self.hunks for line in hunk.added}


# ── outputs ──────────────────────────────────────────────────────────────────────────


class Group(BaseModel):
    """Added code the removal test takes out as one piece."""

    id: str
    kind: Kind
    path: str  # where the group starts: the (first) unit's file, else its first line's
    start: int
    units: list[str] = Field(default_factory=list)  # new/renamed units or edited functions
    renamed_from: list[str] = Field(default_factory=list)
    lines: dict[str, list[int]]  # head lines in the group, per file
    call_sites: dict[str, list[int]] = Field(default_factory=dict)  # of those, call sites
    restored: int = 0  # base lines that taking the group out puts back (modified lines)
    code_lines: int = 0  # lines that aren't blank or comment-only
    uses: list[str] = Field(default_factory=list)  # other groups whose new units it names
    removal: Removal = "parses"
    removal_errors: list[str] = Field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(len(lines) for lines in self.lines.values())


class NotGrouped(BaseModel):
    path: str
    language: str | None = None
    reason: str


class Grouping(BaseModel):
    """The pure result: groups in order, and changed code that wasn't grouped."""

    groups: list[Group] = Field(default_factory=list)
    not_grouped: list[NotGrouped] = Field(default_factory=list)

    def unremovable(self) -> list[Group]:
        return [g for g in self.groups if g.removal != "parses"]


class FluffGroups(Grouping):
    """Grouping of one PR's added code, with the revisions it was built from. Sealed."""

    forge_version: str = __version__
    base: str = ""
    head: str = ""
    python: str = f"{sys.version_info.major}.{sys.version_info.minor}"
    fingerprint: str = ""

    def seal(self) -> FluffGroups:
        payload = self.model_dump(mode="json", exclude={"fingerprint"})
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return self.model_copy(update={"fingerprint": digest})


# ── the syntax tree ──────────────────────────────────────────────────────────────────


def _start(node: ast.stmt) -> int:
    """First line of a statement, decorators included."""
    if isinstance(node, _DEF) and node.decorator_list:
        return min(node.lineno, *(d.lineno for d in node.decorator_list))
    return node.lineno


def _end(node: ast.stmt) -> int:
    return node.end_lineno or node.lineno


def _body_dump(node: ast.stmt) -> str:
    body = node.body if isinstance(node, _DEF) else []
    return ast.dump(ast.Module(body=list(body), type_ignores=[]))


@dataclass(frozen=True)
class _Unit:
    qualname: str
    name: str
    is_class: bool
    start: int  # first decorator line
    header: int  # the def/class line
    end: int
    scope: str  # where it's defined: "module", "class" or "function"
    scope_start: int
    scope_end: int
    body: str  # ast dump of the body, to recognise a rename

    def covers(self, line: int) -> bool:
        return self.start <= line <= self.end


def _units(tree: ast.Module, n_lines: int) -> list[_Unit]:
    """Every function, method and class, nested ones included, in source order."""
    found: list[_Unit] = []

    def visit(node: ast.AST, prefix: str, scope: str, span: tuple[int, int]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _DEF):
                start, end = _start(child), _end(child)
                qualname = prefix + child.name
                is_class = isinstance(child, ast.ClassDef)
                found.append(_Unit(qualname, child.name, is_class, start, child.lineno, end,
                                   scope, span[0], span[1], _body_dump(child)))  # fmt: skip
                visit(child, qualname + ".", "class" if is_class else "function", (start, end))
            else:
                visit(child, prefix, scope, span)

    visit(tree, "", "module", (1, max(n_lines, 1)))
    return sorted(found, key=lambda u: (u.start, u.header, u.qualname))


class _Tree:
    """Statements of one parsed head file, indexed by line."""

    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.parent: dict[int, ast.AST] = {}
        self.block: dict[int, list[ast.stmt]] = {}
        stmts: list[tuple[ast.stmt, int]] = []

        def visit(node: ast.AST, depth: int) -> None:
            for _, value in ast.iter_fields(node):
                for child in value if isinstance(value, list) else [value]:
                    if isinstance(child, ast.stmt):
                        self.parent[id(child)] = node
                        if isinstance(value, list):
                            self.block[id(child)] = value
                        stmts.append((child, depth + 1))
                        visit(child, depth + 1)
                    elif isinstance(child, ast.AST):
                        visit(child, depth)

        visit(tree, 0)
        self.deepest: dict[int, ast.stmt] = {}
        depth_at: dict[int, int] = {}
        for stmt, depth in stmts:
            for line in range(_start(stmt), _end(stmt) + 1):
                if depth > depth_at.get(line, 0):
                    self.deepest[line], depth_at[line] = stmt, depth

    def refs(self) -> list[tuple[str, int, str]]:
        """(name, line, how) for every name, attribute and from-import, in a fixed order."""
        out: list[tuple[str, int, str]] = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Name):
                out.append((node.id, node.lineno, "name"))
            elif isinstance(node, ast.Attribute):
                out.append((node.attr, node.end_lineno or node.lineno, "attr"))
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    out.append((alias.name, getattr(alias, "lineno", node.lineno), "alias"))
        return sorted(set(out))


def _header_end(stmt: ast.stmt) -> int:
    """Last line of a compound statement's header (the line before its first child)."""
    firsts: list[int] = []
    for name in ("body", "orelse", "finalbody"):
        block = getattr(stmt, name, None)
        if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
            firsts.append(_start(block[0]))
    firsts += [h.lineno for h in getattr(stmt, "handlers", [])]
    firsts += [c.pattern.lineno for c in getattr(stmt, "cases", [])]
    return max(stmt.lineno, min(firsts) - 1) if firsts else _end(stmt)


def _compound(stmt: ast.stmt) -> bool:
    return any(isinstance(getattr(stmt, f, None), list) and getattr(stmt, f)
               for f in ("body", "cases"))  # fmt: skip


def _call_site(tree: _Tree, line: int, added: set[int]) -> set[int]:
    """The added lines that go with a reference on ``line``: its whole statement (and any
    enclosing statements that are entirely new and would be left empty), a compound
    statement's header when only the header changed, or just a decorator."""
    stmt = tree.deepest.get(line)
    if stmt is None:
        return {line} & added
    if isinstance(stmt, _DEF) and line < stmt.lineno:  # a decorator
        for deco in stmt.decorator_list:
            if deco.lineno <= line <= (deco.end_lineno or deco.lineno):
                return set(range(deco.lineno, (deco.end_lineno or deco.lineno) + 1)) & added
    span = set(range(_start(stmt), _end(stmt) + 1))
    if _compound(stmt) and not span <= added:
        return set(range(stmt.lineno, _header_end(stmt) + 1)) & added
    while True:  # climb while the enclosing block is entirely new
        parent = tree.parent.get(id(stmt))
        if not isinstance(parent, ast.stmt) or isinstance(parent, _DEF):
            break
        block = tree.block[id(stmt)]
        block_lines = set(range(_start(block[0]), _end(block[-1]) + 1))
        if parent.lineno not in added or not block_lines <= added:
            break
        stmt = parent
    return set(range(_start(stmt), _end(stmt) + 1)) & added


# ── grouping ─────────────────────────────────────────────────────────────────────────

_Key = tuple[str, str, str]  # (kind, path, qualname or "")


class _Union:
    def __init__(self) -> None:
        self.up: dict[_Key, _Key] = {}

    def find(self, key: _Key) -> _Key:
        self.up.setdefault(key, key)
        while self.up[key] != key:
            self.up[key] = self.up[self.up[key]]
            key = self.up[key]
        return key

    def join(self, a: _Key, b: _Key) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            low, high = sorted((ra, rb))
            self.up[high] = low


@dataclass
class _File:
    change: FileChange
    tree: _Tree
    lines: list[str]
    added: set[int]
    units: list[_Unit]
    module: str
    imports: set[str]

    def trivia(self, line: int) -> bool:
        text = self.lines[line - 1] if 0 < line <= len(self.lines) else ""
        text = text.removeprefix(_BOM).strip()
        return not text or text.startswith("#")


def _module(path: str) -> str:
    """``src/pkg/mod.py`` -> ``pkg.mod``, like ``pyast.module_name``, but a top-level
    ``lib.py`` or ``src.py`` keeps its own name instead of being taken for a source root."""
    parts = path.removesuffix(".py").split("/")
    if len(parts) > 1 and parts[0] in ("src", "lib"):
        parts = parts[1:]
    if len(parts) > 1 and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _parse(text: str | None) -> ast.Module | None:
    """The tree of a file's text, or None if it doesn't parse. A leading UTF-8 byte order
    mark is dropped first, as Python does when it reads the file: ``ast.parse`` on a ``str``
    rejects it. Lines don't move (the mark sits on line 1, before any newline)."""
    try:
        return ast.parse((text or "").removeprefix(_BOM))
    except (SyntaxError, ValueError):
        return None


def _prepare(
    changes: Sequence[FileChange],
) -> tuple[list[_File], list[NotGrouped], dict[str, ast.Module]]:
    files: list[_File] = []
    skipped: list[NotGrouped] = []
    befores: dict[str, ast.Module] = {}
    for change in sorted(changes, key=lambda c: c.path):
        added = change.added
        if change.after is None or not added:
            continue  # deleted file or deletions only: no added code
        if change.language != "python" or not change.path.endswith(".py"):
            reason = (f"{change.language}: not grouped yet" if change.language != "python"
                      else "Python stub or non-.py file: not grouped")  # fmt: skip
            skipped.append(NotGrouped(path=change.path, language=change.language, reason=reason))
            continue
        after = _parse(change.after)
        if after is None:
            skipped.append(NotGrouped(path=change.path, language="python",
                                      reason="does not parse at head"))  # fmt: skip
            continue
        before = _parse(change.before) if change.before is not None else ast.Module([], [])
        if before is None:
            skipped.append(NotGrouped(path=change.path, language="python",
                                      reason="does not parse at base"))  # fmt: skip
            continue
        befores[change.path] = before
        lines = _lines(change.after)
        module = _module(change.path)
        is_package = change.path.endswith("__init__.py")
        files.append(_File(change, _Tree(after), lines, added, _units(after, len(lines)),
                           module, pyast.imports(after, module, is_package)))  # fmt: skip
    return files, skipped, befores


def _new_units(file: _File, before: ast.Module) -> list[tuple[_Unit, str | None]]:
    """Top-most units whose header is added and whose name is new: (unit, renamed from)."""
    old = _units(before, 0)
    old_names = {u.qualname for u in old}
    new_names = {u.qualname for u in file.units}
    gone = [u for u in old if u.qualname not in new_names]
    out: list[tuple[_Unit, str | None]] = []
    for unit in file.units:
        if unit.qualname in old_names or unit.header not in file.added:
            continue
        if any(o.covers(unit.start) and o is not unit for o, _ in out):
            continue  # nested in a new unit: part of it
        parent = unit.qualname.rpartition(".")[0]
        same = [g for g in gone if g.qualname.rpartition(".")[0] == parent
                and g.is_class == unit.is_class and g.body == unit.body]  # fmt: skip
        out.append((unit, same[0].qualname if len(same) == 1 else None))
    return out


def _matches(unit: _Unit, owner: _File, file: _File, name: str, line: int, how: str) -> bool:
    """Whether a reference in ``file`` can name ``unit`` (defined in ``owner``)."""
    if name != unit.name or (unit.covers(line) and file is owner):
        return False
    in_scope = unit.scope_start <= line <= unit.scope_end
    if file is not owner:  # another file: only through an import of the unit's module
        if unit.scope == "function" or owner.module not in file.imports:
            return False
        return how == "attr" if unit.scope == "class" else True
    if unit.scope == "module":
        return True
    if unit.scope == "class":
        return how == "attr" or (how == "name" and in_scope)
    return in_scope and how != "alias"


def group(changes: Sequence[FileChange]) -> Grouping:
    """Group the added code of a change set. Pure: same inputs, same groups, same order."""
    files, skipped, befores = _prepare(changes)
    union = _Union()
    owner_of: dict[tuple[str, int], _Key] = {}
    call_sites: dict[_Key, set[tuple[str, int]]] = {}
    renamed: dict[_Key, str] = {}
    unit_start: dict[_Key, tuple[str, int]] = {}
    edges: set[tuple[_Key, _Key]] = set()

    def claim(path: str, line: int, key: _Key) -> None:
        union.find(key)
        current = owner_of.get((path, line))
        if current is None:
            owner_of[(path, line)] = key
        elif current != key:
            union.join(current, key)

    # 1. New and renamed units own every added line in their span.
    tops: list[tuple[_File, _Unit, _Key]] = []
    for file in files:
        for unit, old in _new_units(file, befores[file.change.path]):
            key: _Key = ("renamed" if old else "new", file.change.path, unit.qualname)
            if old:
                renamed[key] = old
            unit_start[key] = (file.change.path, unit.start)
            tops.append((file, unit, key))
            for line in range(unit.start, unit.end + 1):
                if line in file.added:
                    claim(file.change.path, line, key)

    # 2. Added statements that name a new unit join its group (call sites, imports).
    refs = {file.change.path: file.tree.refs() for file in files}
    for owner, unit, key in tops:
        for file in files:
            path = file.change.path
            for name, line, how in refs[path]:
                if line not in file.added or not _matches(unit, owner, file, name, line, how):
                    continue
                inside = [k for f, u, k in tops if f is file and u.covers(line) and k != key]
                if inside:
                    edges.add((inside[0], key))
                    continue
                for site in sorted(_call_site(file.tree, line, file.added)):
                    claim(path, site, key)
                    call_sites.setdefault(key, set()).add((path, site))

    # 3. Everything else: the innermost existing function, else the file.
    for file in files:
        path = file.change.path
        functions = [u for u in file.units if not u.is_class]
        for hunk in file.change.hunks:
            code = [line for line in hunk.added if not file.trivia(line)]
            for line in hunk.added:
                if (path, line) in owner_of:
                    continue
                anchor = line
                if file.trivia(line) and code:  # blank and comment lines go with their code
                    after = [c for c in code if c > line]
                    anchor = after[0] if after else code[-1]
                if (path, anchor) in owner_of and anchor != line:
                    claim(path, line, owner_of[(path, anchor)])
                    continue
                covering = [u for u in functions if u.covers(anchor)]
                if covering:
                    inner = max(covering, key=lambda u: (u.start, u.header))
                    claim(path, line, ("edit", path, inner.qualname))
                else:
                    claim(path, line, ("module", path, ""))

    # 4. A modified hunk is reverted as a whole, so its lines stay in one group.
    for file in files:
        path = file.change.path
        for hunk in file.change.hunks:
            if hunk.replaces:
                first = owner_of[(path, hunk.new_start)]
                for line in hunk.added:
                    union.join(first, owner_of[(path, line)])

    return Grouping(groups=_build(files, union, owner_of, call_sites, renamed, unit_start,
                                  edges), not_grouped=skipped)  # fmt: skip


def _build(
    files: list[_File],
    union: _Union,
    owner_of: dict[tuple[str, int], _Key],
    call_sites: dict[_Key, set[tuple[str, int]]],
    renamed: dict[_Key, str],
    unit_start: dict[_Key, tuple[str, int]],
    edges: set[tuple[_Key, _Key]],
) -> list[Group]:
    members: dict[_Key, list[_Key]] = {}
    for key in sorted(union.up):
        members.setdefault(union.find(key), []).append(key)
    lines: dict[_Key, dict[str, set[int]]] = {}
    for (path, line), key in owner_of.items():
        lines.setdefault(union.find(key), {}).setdefault(path, set()).add(line)
    by_path = {f.change.path: f for f in files}
    ids = {root: _group_id(keys) for root, keys in members.items()}
    groups: list[Group] = []
    for root, keys in members.items():
        if root not in lines:
            continue
        keys = sorted(keys, key=lambda k: (_KIND_ORDER[k[0]], k[1], unit_start.get(k, ("", 0))))
        units = [k for k in keys if k[0] in ("new", "renamed")]
        kind: Kind
        if any(k[0] == "new" for k in keys):
            kind = "new-unit"
        elif units:
            kind = "renamed-unit"
        elif any(k[0] == "edit" for k in keys):
            kind = "edit"
        else:
            kind = "module"
        file_lines = lines[root]
        if units:
            path, start = min(unit_start[k] for k in units)
            names = [k[2] for k in sorted(units, key=lambda k: unit_start[k])]
        else:
            path = min(file_lines)
            start = min(file_lines[path])
            names = sorted(k[2] for k in keys if k[0] == "edit")
        sites: dict[str, set[int]] = {}
        for key in keys:
            for site_path, site_line in call_sites.get(key, set()):
                sites.setdefault(site_path, set()).add(site_line)
        restored = sum(
            h.old_len
            for p in file_lines
            for h in by_path[p].change.hunks
            if h.replaces and h.new_start in file_lines[p]
        )
        code = sum(1 for p, ls in file_lines.items() for ln in ls if not by_path[p].trivia(ln))
        uses = sorted({ids[union.find(b)] for a, b in edges
                       if union.find(a) == root and union.find(b) != root})  # fmt: skip
        groups.append(Group(
            id=ids[root], kind=kind, path=path, start=start, units=names,
            renamed_from=[renamed[k] for k in sorted(units, key=lambda k: unit_start[k])
                          if k in renamed],
            lines={p: sorted(ls) for p, ls in sorted(file_lines.items())},
            call_sites={p: sorted(ls) for p, ls in sorted(sites.items())},
            restored=restored, code_lines=code, uses=uses,
        ))  # fmt: skip
    groups.sort(key=lambda g: (g.path, g.start, g.id))
    changes = [f.change for f in files]
    return [_check(g, changes) for g in groups]


def _group_id(keys: Iterable[_Key]) -> str:
    """Stable across pushes that only move lines: hashes units and functions, not lines."""
    payload = json.dumps(sorted(keys), separators=(",", ":"))
    return "fg-" + hashlib.sha256(payload.encode()).hexdigest()[:12]


# ── taking a group out ───────────────────────────────────────────────────────────────


def revert(change: FileChange, lines: Iterable[int]) -> str:
    """The head text with these added lines taken out: dropped, and the base lines of any
    modified hunk they belong to put back. Lines not added by the change are ignored."""
    drop = set(lines) & change.added
    head = _lines(change.after)
    base = _lines(change.before)
    insert: dict[int, list[str]] = {}
    for hunk in change.hunks:
        if hunk.replaces and hunk.new_start in drop:
            old = base[hunk.old_start - 1 : hunk.old_start - 1 + hunk.old_len]
            insert[hunk.new_start] = [ln if ln.endswith("\n") else ln + "\n" for ln in old]
    out: list[str] = []
    for number, text in enumerate(head, start=1):
        out += insert.get(number, [])
        if number not in drop:
            out.append(text)
    return "".join(out)


def without(changes: Sequence[FileChange], target: Group) -> dict[str, str]:
    """Each file the group touches, as it reads with the group taken out."""
    by_path = {c.path: c for c in changes}
    return {path: revert(by_path[path], lines) for path, lines in target.lines.items()}


def _check(target: Group, changes: Sequence[FileChange]) -> Group:
    errors: list[str] = []
    for path, text in without(changes, target).items():
        try:
            ast.parse(text.removeprefix(_BOM))
        except SyntaxError as exc:
            errors.append(f"{path}:{exc.lineno}: {exc.msg}")
        except ValueError as exc:
            errors.append(f"{path}: {exc}")
    if errors:
        return target.model_copy(update={"removal": "does-not-parse", "removal_errors": errors})
    return target


# ── from a PR ────────────────────────────────────────────────────────────────────────


def changes_of(ctx: Context) -> tuple[list[FileChange], list[NotGrouped]]:
    """The PR's changed code files as inputs, and the ones that are never grouped (tests)."""
    out: list[FileChange] = []
    skipped: list[NotGrouped] = []
    python = ctx.standards.get("python")
    for path in sorted(ctx.changed):
        language = ctx.language_of(path)
        if language is None:
            continue  # not code
        tests = python.tests if python is not None and language == "python" else None
        if tests is not None and globs.match_any(
            path, [*tests.paths, *tests.trusted_paths(), *testrun.RUNNER_CONFIG]
        ):
            reason = "tests: the removal test's oracle, never fluff"
            skipped.append(NotGrouped(path=path, language=language, reason=reason))
            continue
        diff = ctx.git("diff", "--no-renames", "-U0", ctx.compare_sha, ctx.head_sha, "--",
                        gitutil.literal_pathspec(path))  # fmt: skip
        out.append(FileChange(path, ctx.read("base", path), ctx.read("head", path),
                              tuple(parse_diff(diff)), language))  # fmt: skip
    return out, skipped


def collect(ctx: Context) -> FluffGroups:
    """Group one PR's added code. Reads the trees only; runs nothing from the PR."""
    changes, skipped = changes_of(ctx)
    result = group(changes)
    not_grouped = sorted([*skipped, *result.not_grouped], key=lambda n: n.path)
    return FluffGroups(base=ctx.compare_sha, head=ctx.head_sha, groups=result.groups,
                       not_grouped=not_grouped).seal()  # fmt: skip


def load(path: Path) -> FluffGroups:
    return FluffGroups.model_validate_json(path.read_text(encoding="utf-8"))


# ── showing it ───────────────────────────────────────────────────────────────────────


def summary(report: Grouping) -> str:
    bad = len(report.unremovable())
    text = f"{len(report.groups)} group(s)"
    if bad:
        text += f", {bad} that can't be taken out cleanly"
    if report.not_grouped:
        text += f", {len(report.not_grouped)} file(s) not grouped"
    return text


def _where(g: Group) -> str:
    files = len(g.lines)
    return f"`{g.path}:{g.start}`" + (f" (+{files - 1} file(s))" if files > 1 else "")


def markdown(report: Grouping, limit: int = 40) -> str:
    """The groups as a table, for a terminal or a PR comment. Informational only."""
    out = ["### Fluff groups (input to the removal test; informational)", ""]
    if not report.groups:
        out.append("No added Python code to group.")
    else:
        out += ["| Group | Kind | Where | Units | Lines (code) | Taken out |",
                "|---|---|---|---|---|---|"]  # fmt: skip
        for g in report.groups[:limit]:
            names = ", ".join(f"`{u}`" for u in g.units) or "module level"
            if g.renamed_from:
                names += " (was " + ", ".join(f"`{u}`" for u in g.renamed_from) + ")"
            removal = "parses" if g.removal == "parses" else "**doesn't parse**"
            out.append(f"| `{g.id}` | {g.kind} | {_where(g)} | {names} | "
                       f"{g.size} ({g.code_lines}) | {removal} |")  # fmt: skip
        if len(report.groups) > limit:
            out.append(f"\n…and {len(report.groups) - limit} more in the JSON.")
    for g in report.unremovable():
        out.append(f"\n`{g.id}` can't be taken out cleanly: " + "; ".join(g.removal_errors))
    if report.not_grouped:
        out += ["", "Not grouped:", ""]
        out += [f"- `{n.path}`: {n.reason}" for n in report.not_grouped]
    return "\n".join(out) + "\n"
