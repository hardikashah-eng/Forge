"""Maintainability: changed-line coverage, tests, docs and new dependencies. See the spec."""

from __future__ import annotations

import ast
import hashlib
import os
import posixpath
import re
import tomllib
import xml.etree.ElementTree as ET  # noqa: S405 - parsing a report from the trusted CI job
from pathlib import Path

from forge import pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, _langs, combine, signal
from forge.spec import Spec

_REQ_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
# A bare URL or VCS link (https://…, git+ssh://…, file:///…) names no package; a name that
# merely starts with "http" (httpx, httplib2) is a package.
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _names(requirements: list[str]) -> set[str]:
    found: set[str] = set()
    for line in requirements:
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+")) or _URL.match(line):
            continue
        match = _REQ_NAME.match(line)
        if match:
            found.add(_normalize(match.group(1)))
    return found


def _dependencies(tree: Path) -> set[str]:
    found: set[str] = set()
    pyproject = tree / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError:
            data = {}
        project = data.get("project", {})
        found |= _names(list(project.get("dependencies", [])))
        for extra in project.get("optional-dependencies", {}).values():
            found |= _names(list(extra))
        for group in data.get("dependency-groups", {}).values():
            found |= _names([g for g in group if isinstance(g, str)])
    for req in sorted(tree.glob("requirements*.txt")):
        if not req.is_file():  # a directory or dangling link with the name declares nothing
            continue
        found |= _names(req.read_text(encoding="utf-8", errors="replace").splitlines())
    return found


_MANIFESTS = ("go.mod", "Cargo.toml", "package.json", "vcpkg.json", "conanfile.txt")


def _other_dependencies(tree: Path) -> set[str]:
    """Declared dependencies of Go, Rust, TypeScript and C++ projects anywhere in the tree,
    prefixed by ecosystem (``go:``, ``cargo:``, ``npm:``, ``vcpkg:``, ``conan:``)."""
    found: set[str] = set()
    for path in sorted(tree.rglob("*")):
        rel = path.relative_to(tree).as_posix()
        if (
            path.name not in _MANIFESTS
            or any(part in ("node_modules", "vendor", "target", ".git") for part in rel.split("/"))
            or not path.is_file()  # a directory or dangling link with a manifest's name
        ):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if path.name == "go.mod":
            found |= _go_requires(text)
        elif path.name == "Cargo.toml":
            found |= _cargo_dependencies(text)
        elif path.name == "package.json":
            found |= _npm_dependencies(text)
        elif path.name == "vcpkg.json":
            found |= _vcpkg_dependencies(text)
        else:
            found |= _conan_requires(text)
    return found


def _go_requires(text: str) -> set[str]:
    found: set[str] = set()
    block = False
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if line.startswith("require ("):
            block = True
            continue
        if block and line == ")":
            block = False
            continue
        if line.startswith("require "):
            line = line.removeprefix("require ").strip()
        elif not block:
            continue
        if line and "// indirect" not in raw:
            found.add("go:" + line.split()[0])
    return found


def _cargo_dependencies(text: str) -> set[str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return set()
    sections = [data.get(k, {}) for k in ("dependencies", "dev-dependencies",
                                          "build-dependencies")]  # fmt: skip
    targets = data.get("target", {})
    for target in targets.values() if isinstance(targets, dict) else []:
        if isinstance(target, dict):
            sections += [target.get("dependencies", {})]
    workspace = data.get("workspace", {})
    if isinstance(workspace, dict):
        sections.append(workspace.get("dependencies", {}))
    return {"cargo:" + name for section in sections if isinstance(section, dict)
            for name in section}  # fmt: skip


def _npm_dependencies(text: str) -> set[str]:
    import json

    try:
        data = json.loads(text)
    except ValueError:
        return set()
    if not isinstance(data, dict):  # a JSON array, string or null: declares nothing
        return set()
    keys = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
    sections = [data.get(key) for key in keys]
    return {"npm:" + name for section in sections if isinstance(section, dict)
            for name in section}  # fmt: skip


def _vcpkg_dependencies(text: str) -> set[str]:
    import json

    try:
        data = json.loads(text)
    except ValueError:
        return set()
    deps = data.get("dependencies") if isinstance(data, dict) else None
    out = set()
    for dep in deps if isinstance(deps, list) else []:
        name = dep if isinstance(dep, str) else dep.get("name") if isinstance(dep, dict) else None
        if name:
            out.add("vcpkg:" + str(name))
    return out


def _conan_requires(text: str) -> set[str]:
    found: set[str] = set()
    section = ""
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line.startswith("[") and line.endswith("]"):
            section = line
            continue
        if section in ("[requires]", "[tool_requires]", "[build_requires]") and line:
            found.add("conan:" + line.split("/", 1)[0])
    return found


def _inside(tree: Path, rel: str, *, dir_: bool) -> bool:
    """Whether ``rel`` names a directory (or file) of the tree, never a path outside it."""
    if rel.startswith("/") or ".." in rel.split("/"):
        return False
    return (tree / rel).is_dir() if dir_ else (tree / rel).is_file()


def _source_dirs(sources: list[str], tree: Path) -> list[str] | None:
    """Each ``<source>`` as a directory of the head tree, or None when they can't be placed.

    The CI checkout's root is the one ancestor shared by every source under which the
    source's remaining path is a directory of the tree.
    """
    common: set[str] | None = None
    for source in sources:
        parts = source.replace("\\", "/").rstrip("/").split("/")
        roots = {
            "/".join(parts[:i]) for i in range(len(parts) + 1)
            if _inside(tree, "/".join(parts[i:]), dir_=True)
        }  # fmt: skip
        common = roots if common is None else common & roots
    if not common or len(common) != 1:
        return None
    root = next(iter(common))
    return [s.replace("\\", "/").rstrip("/")[len(root) :].strip("/") for s in sources]


def _keys(
    filename: str, sources: list[str], dirs: list[str] | None, tree: Path | None
) -> list[str]:
    """The keys a report name is filed under.

    Without placing (one source, no tree, or sources Forge can't place) that's the name
    and the name under each source, as always. With several placed sources, a name found
    in the head tree under exactly one of them is keyed by that file's path alone; a name
    found under more than one gets no key, because a ``<class>`` doesn't say which source
    it's from. A name found under none keeps its usual keys.
    """
    usual = [filename, *(f"{s}/{filename}" for s in sources)]
    if dirs is None or tree is None:
        return usual
    found = {posixpath.normpath(f"{d}/{filename}".lstrip("/")) for d in dirs}
    found = {p for p in found if _inside(tree, p, dir_=False)}
    if len(found) == 1:
        return [found.pop()]
    return [] if found else usual


def _coverage(report: Path, tree: Path | None = None) -> dict[str, dict[int, int]]:
    """filename -> {line: hits} from a Cobertura XML report. Given the head tree, names in
    a report with several sources are placed against it (see ``_keys``)."""
    root = ET.parse(report).getroot()  # noqa: S314 - trusted CI artifact
    sources = [s.text.strip().rstrip("/") for s in root.iter("source") if s.text]
    by_name: dict[str, dict[int, int]] = {}
    for cls in root.iter("class"):
        hits = {
            int(line.get("number", "0")): int(line.get("hits", "0")) for line in cls.iter("line")
        }
        by_name.setdefault(cls.get("filename", ""), {}).update(hits)
    dirs = _source_dirs(sources, tree) if tree is not None and len(sources) > 1 else None
    lines: dict[str, dict[int, int]] = {}
    for filename, hits in by_name.items():
        for key in _keys(filename, sources, dirs, tree):
            lines.setdefault(key, {}).update(hits)
    return lines


def _hits_for(lines: dict[str, dict[int, int]], path: str) -> dict[int, int] | None:
    """The report entry for a changed file: the one sharing the most trailing path parts.

    A report rooted at the package names ``src/pkg/sub/geo.py`` as ``sub/geo.py``, and
    ``src/pkg/geo.py`` as ``geo.py``; both are suffixes of the first path, so the longer
    one wins. Ties go to an exact match, then to the first entry in report order.
    """
    best: tuple[int, bool] | None = None
    found: dict[int, int] | None = None
    for key, hits in lines.items():
        if key == path or key.endswith("/" + path):
            rank = (path.count("/") + 1, key == path)
        elif path.endswith("/" + key):
            rank = (key.count("/") + 1, False)
        else:
            continue
        if best is None or rank > best:
            best, found = rank, hits
    return found


class Maintainability(Dimension):
    id = "maintainability"
    title = "Maintainability"
    order = 30
    spec_file = "scoring/maintainability.v2.md"
    spec_sha256 = "f16f668af7a2460694a2e47e1b3461a43a3d69cf2034b2c3f58a52f176a2b69d"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        python = ctx.changed_in("python")
        prod = [p for p in python if not ctx.is_test(p)]
        tests = [p for p in python if ctx.is_test(p)]
        other_prod = _langs.changed(ctx)
        prod += other_prod
        tests += _langs.changed(ctx, tests=True)
        if not python and not other_prod and not tests and not self._deps_changed(ctx):
            return result

        prod_added = sum(len(ctx.line_changes(p)[0]) for p in prod)
        test_added = sum(len(ctx.line_changes(p)[0]) for p in tests)
        coverage = self._changed_line_coverage(ctx, spec, prod, result)
        docs = self._docs(ctx, [p for p in prod if p.endswith(".py")], result)
        docs = self._docs_other(ctx, other_prod, docs, result)
        base_deps = _dependencies(ctx.base_tree) | _other_dependencies(ctx.base_tree)
        head_deps = _dependencies(ctx.head_tree) | _other_dependencies(ctx.head_tree)
        new_deps = sorted(head_deps - base_deps)
        for dep in new_deps:
            result.items.append(
                Item(signal="dependencies", path="", message=f"new dependency {dep}")
            )
        signals = [
            signal(spec, "coverage", coverage[0], coverage[1]),
            signal(spec, "tests", test_added / prod_added if prod_added else None,
                   f"{test_added} test lines for {prod_added} production lines"),
            signal(spec, "docs", docs[0], docs[1]),
            signal(spec, "dependencies", float(len(new_deps)), ", ".join(new_deps)),
        ]  # fmt: skip
        result.signals = signals
        result.score, partial = combine(signals, result.direction)
        if coverage[0] is None:
            result.incomplete.append("no coverage report from CI; coverage not measured")
        return result

    def _deps_changed(self, ctx: Context) -> bool:
        return any(
            p == "pyproject.toml"
            or (p.startswith("requirements") and p.endswith(".txt"))
            or p.rsplit("/", 1)[-1] in _MANIFESTS
            for p in ctx.changed
        )

    def _docs_other(
        self, ctx: Context, files: list[str], python: tuple[float | None, str],
        result: DimensionResult,
    ) -> tuple[float | None, str]:  # fmt: skip
        """Adds new public functions and methods in Go, Rust, TypeScript and C++ files to
        the docs count (a doc comment right above, in the language's style)."""
        total = documented = 0
        if python[0] is not None:
            done, of = python[1].split(" of ")[0], python[1].split(" of ")[1].split()[0]
            documented, total = int(done), int(of)
        for path in files:
            head = _langs.module(ctx, "head", path)
            if head is None:
                continue
            base = _langs.module(ctx, "base", path)
            for name, func in _langs.new_public(base, head).items():
                total += 1
                if func.has_doc:
                    documented += 1
                else:
                    result.items.append(
                        Item(signal="docs", path=path, line=func.start,
                             message=f"new public {name} has no doc comment")
                    )  # fmt: skip
        if not total:
            return None, "no new public symbols"
        return documented / total, f"{documented} of {total} new public symbols"

    def _changed_line_coverage(
        self, ctx: Context, spec: Spec, prod: list[str], result: DimensionResult
    ) -> tuple[float | None, str]:
        location = os.environ.get(str(spec.params["coverage_env"]), "")
        if not location or not Path(location).is_file():
            return None, "no coverage report"
        report = Path(location)
        result.extra["coverage_report_sha256"] = hashlib.sha256(report.read_bytes()).hexdigest()
        lines = _coverage(report, ctx.head_tree)
        executable = covered = 0
        for path in prod:
            hits = _hits_for(lines, path)
            if hits is None:
                continue
            for line in sorted(ctx.line_changes(path)[0]):
                if line in hits:
                    executable += 1
                    if hits[line] > 0:
                        covered += 1
                    else:
                        result.items.append(
                            Item(signal="coverage", path=path, line=line,
                                 message="changed line never executed by the tests")
                        )  # fmt: skip
        if not executable:
            return None, "no changed executable lines in the report"
        return covered / executable, f"{covered} of {executable} changed executable lines"

    def _docs(
        self, ctx: Context, prod: list[str], result: DimensionResult
    ) -> tuple[float | None, str]:
        total = documented = 0
        for path in prod:
            head = pyast.parse(ctx.read("head", path))
            if head is None:
                continue
            base = pyast.parse(ctx.read("base", path))
            old = pyast.public_symbols(base) if base else {}
            for name, node in pyast.public_symbols(head).items():
                if name in old:
                    continue
                total += 1
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and (
                    ast.get_docstring(node) is not None
                ):
                    documented += 1
                else:
                    result.items.append(
                        Item(signal="docs", path=path, line=getattr(node, "lineno", 0),
                             message=f"new public {name} has no docstring")
                    )  # fmt: skip
        if not total:
            return None, "no new public symbols"
        return documented / total, f"{documented} of {total} new public symbols"
