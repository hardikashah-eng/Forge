"""Maintainability: changed-line coverage, tests, docs and new dependencies. See the spec."""

from __future__ import annotations

import ast
import hashlib
import os
import re
import tomllib
import xml.etree.ElementTree as ET  # noqa: S405 - parsing a report from the trusted CI job
from pathlib import Path

from forge import pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, combine, signal
from forge.spec import Spec

_REQ_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _names(requirements: list[str]) -> set[str]:
    found: set[str] = set()
    for line in requirements:
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http")):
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
        found |= _names(req.read_text(encoding="utf-8", errors="replace").splitlines())
    return found


def _coverage(report: Path) -> dict[str, dict[int, int]]:
    """filename -> {line: hits} from a Cobertura XML report."""
    root = ET.parse(report).getroot()  # noqa: S314 - trusted CI artifact
    sources = [s.text.strip().rstrip("/") for s in root.iter("source") if s.text]
    lines: dict[str, dict[int, int]] = {}
    for cls in root.iter("class"):
        filename = cls.get("filename", "")
        hits = {
            int(line.get("number", "0")): int(line.get("hits", "0")) for line in cls.iter("line")
        }
        for prefix in ["", *sources]:
            key = f"{prefix}/{filename}" if prefix else filename
            lines.setdefault(key, {}).update(hits)
    return lines


class Maintainability(Dimension):
    id = "maintainability"
    title = "Maintainability"
    order = 30
    spec_file = "scoring/maintainability.v1.md"
    spec_sha256 = "89daba34396b532e8278f9264b5e8dbfab9b0d2f0cdf412c7d9c313b5a005302"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        python = ctx.changed_in("python")
        prod = [p for p in python if not ctx.is_test(p)]
        tests = [p for p in python if ctx.is_test(p)]
        if not python and not self._deps_changed(ctx):
            return result

        prod_added = sum(len(ctx.line_changes(p)[0]) for p in prod)
        test_added = sum(len(ctx.line_changes(p)[0]) for p in tests)
        coverage = self._changed_line_coverage(ctx, spec, prod, result)
        docs = self._docs(ctx, prod, result)
        base_deps, head_deps = _dependencies(ctx.base_tree), _dependencies(ctx.head_tree)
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
            p == "pyproject.toml" or (p.startswith("requirements") and p.endswith(".txt"))
            for p in ctx.changed
        )

    def _changed_line_coverage(
        self, ctx: Context, spec: Spec, prod: list[str], result: DimensionResult
    ) -> tuple[float | None, str]:
        location = os.environ.get(str(spec.params["coverage_env"]), "")
        if not location or not Path(location).is_file():
            return None, "no coverage report"
        report = Path(location)
        result.extra["coverage_report_sha256"] = hashlib.sha256(report.read_bytes()).hexdigest()
        lines = _coverage(report)
        executable = covered = 0
        for path in prod:
            hits = next((v for k, v in lines.items() if k == path or k.endswith("/" + path)
                         or path.endswith("/" + k)), None)  # fmt: skip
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
