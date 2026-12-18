"""Test integrity: catch a PR that makes tests pass by removing, skipping or weakening them.

Compares every test function in the changed and deleted test files at base and head.
A test that moved to another changed file is matched by name, so moving is not removal.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from forge import globs
from forge.findings import Finding

_SKIP_WORDS = ("skip", "xfail")


@dataclass(frozen=True)
class _TestInfo:
    path: str
    name: str
    line: int
    asserts: int
    skipped: bool


def _is_skip_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    return name in ("skip", "skipTest", "xfail")


def _count_asserts(fn: ast.AST) -> int:
    count = 0
    for node in ast.walk(fn):
        if isinstance(node, ast.Assert):
            count += 1
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr.startswith("assert") or node.func.attr == "raises":
                count += 1
    return count


def _tests_in(root: Path, path: str) -> list[_TestInfo]:
    try:
        tree = ast.parse((root / path).read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return []  # unparsable files are reported by lint (syntax error), not here
    found: list[_TestInfo] = []

    def visit(body: list[ast.stmt], class_skipped: bool, prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                skipped = class_skipped or _decorated_skip(node.decorator_list)
                visit(node.body, skipped, f"{prefix}{node.name}.")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                node.name.startswith("test")
            ):
                skipped = (
                    class_skipped
                    or _decorated_skip(node.decorator_list)
                    or any(_is_skip_call(n) for n in ast.walk(node))
                )
                found.append(
                    _TestInfo(path, prefix + node.name, node.lineno, _count_asserts(node), skipped)
                )

    visit(tree.body, False, "")
    return found


def _decorated_skip(decorators: list[ast.expr]) -> bool:
    return any(word in ast.unparse(d) for d in decorators for word in _SKIP_WORDS)


def _finding(code: str, info: _TestInfo, message: str) -> Finding:
    return Finding(
        kind="integrity",
        tool="forge",
        code=code,
        path=info.path,
        line=info.line,
        message=message,
        snippet=info.name,
        tier="defect",
    )


def python_test_integrity(
    base_root: Path,
    head_root: Path,
    changed: list[str],
    deleted: list[str],
    test_paths: list[str],
) -> list[Finding]:
    base_files = [p for p in changed + deleted if globs.match_any(p, test_paths)]
    head_files = [p for p in changed if globs.match_any(p, test_paths)]
    base_tests = [
        t for p in base_files if (base_root / p).is_file() for t in _tests_in(base_root, p)
    ]
    head_tests = [
        t for p in head_files if (head_root / p).is_file() for t in _tests_in(head_root, p)
    ]

    head_by_key = {(t.path, t.name): t for t in head_tests}
    head_by_name: dict[str, _TestInfo] = {}
    for t in head_tests:
        head_by_name.setdefault(t.name, t)

    findings: list[Finding] = []
    for old in sorted(base_tests, key=lambda t: (t.path, t.line)):
        new = head_by_key.get((old.path, old.name)) or head_by_name.get(old.name)
        if new is None:
            findings.append(_finding("test-removed", old, f"test {old.name} was removed"))
            continue
        if new.skipped and not old.skipped:
            findings.append(_finding("test-skipped", new, f"test {new.name} is now skipped"))
        if new.asserts < old.asserts:
            findings.append(
                _finding(
                    "assertions-reduced",
                    new,
                    f"test {new.name} checks less: {old.asserts} → {new.asserts} assertions",
                )
            )
    return findings
