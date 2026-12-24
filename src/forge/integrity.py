"""Test integrity: catch a PR that makes tests pass by removing, skipping or weakening them,
in every supported language.

Every test case in a language's changed and deleted files is compared between base and
head through the code model (forge.codemodel), so Python, Go, Rust (including inline
``#[cfg(test)]`` modules), TypeScript and C++ (GoogleTest, Catch2) are judged the same way.
A test that moved to another changed file is matched by name, so moving is not removal;
a same-named test that file already had is a different test and never stands in for it.

- ``test-removed``: a test that existed at base is gone;
- ``test-skipped``: a test that ran at base is skipped at head (skip/xfail/ignore/todo,
  ``DISABLED_`` prefixes, ``GTEST_SKIP``, ``t.Skip``);
- ``assertions-reduced``: a test makes fewer assertions than at base;
- ``assertion-trivial``: a test gained an assertion that can never fail
  (``assert True``, ``expect(true).toBe(true)``, ``assert!(true)``, ``EXPECT_EQ(1, 1)``);
- ``test-without-assertions``: a new test that asserts nothing.
"""

from __future__ import annotations

from pathlib import Path

from forge import codemodel
from forge.codemodel import TestCase
from forge.findings import Finding


def _finding(code: str, path: str, test: TestCase, message: str) -> Finding:
    return Finding(
        kind="integrity",
        tool="forge",
        code=code,
        path=path,
        line=test.start,
        message=message,
        snippet=test.report_name or test.name,  # as test evidence names it
        tier="defect",
    )


def _cases(root: Path, paths: list[str]) -> list[tuple[str, TestCase]]:
    out: list[tuple[str, TestCase]] = []
    for path in paths:
        file = root / path
        if not file.is_file():
            continue
        module = codemodel.parse(path, file.read_text(encoding="utf-8", errors="replace"))
        if module is not None:
            out += [(path, t) for t in module.tests]
    return out


def _moves(
    base: list[tuple[str, TestCase]],
    head: list[tuple[str, TestCase]],
    head_by_key: dict[tuple[str, str], tuple[str, TestCase]],
    base_keys: set[tuple[str, str]],
) -> dict[tuple[str, str], tuple[str, TestCase]]:
    """Base tests gone from their own file, each paired with the head test it moved to.

    A test moved only if a same-named test *arrived* in another file: one that file didn't
    have at base. A same-named test that was already there is a different test, so it can't
    stand in for the one removed. Each arrival takes at most one removed test, earliest
    file and line first.
    """
    arrivals: dict[str, list[tuple[str, TestCase]]] = {}
    for p, t in sorted(head, key=lambda pt: (pt[0], pt[1].start)):
        if (p, t.name) not in base_keys:
            arrivals.setdefault(t.name, []).append((p, t))
    moved: dict[tuple[str, str], tuple[str, TestCase]] = {}
    for path, old in sorted(base, key=lambda pt: (pt[0], pt[1].start)):
        key = (path, old.name)
        if key in head_by_key or key in moved:
            continue
        candidates = arrivals.get(old.name)
        if candidates:
            moved[key] = candidates.pop(0)
    return moved


def check_tests(
    base_root: Path, head_root: Path, changed: list[str], deleted: list[str]
) -> list[Finding]:
    """Integrity findings for one language's changed and deleted files."""
    base = _cases(base_root, sorted(set(changed + deleted)))
    head = _cases(head_root, sorted(set(changed) - set(deleted)))
    head_by_key = {(p, t.name): (p, t) for p, t in head}
    base_keys = {(p, t.name) for p, t in base}
    moved = _moves(base, head, head_by_key, base_keys)

    findings: list[Finding] = []
    for path, old in sorted(base, key=lambda pt: (pt[0], pt[1].start)):
        match = head_by_key.get((path, old.name)) or moved.get((path, old.name))
        if match is None:
            findings.append(_finding("test-removed", path, old, f"test {old.name} was removed"))
            continue
        new_path, new = match
        if new.skipped and not old.skipped:
            findings.append(
                _finding("test-skipped", new_path, new, f"test {new.name} is now skipped")
            )
        if new.asserts < old.asserts:
            findings.append(
                _finding(
                    "assertions-reduced",
                    new_path,
                    new,
                    f"test {new.name} checks less: {old.asserts} → {new.asserts} assertions",
                )
            )
        if new.trivial > old.trivial:
            findings.append(
                _finding(
                    "assertion-trivial",
                    new_path,
                    new,
                    f"test {new.name} gained {new.trivial - old.trivial} assertion(s) "
                    "that can never fail",
                )
            )
    arrived = {(p, t.name) for p, t in moved.values()}
    for path, new in head:
        if (path, new.name) in base_keys or (path, new.name) in arrived or new.skipped:
            continue
        if new.asserts == 0:
            message = f"new test {new.name} asserts nothing"
            findings.append(_finding("test-without-assertions", path, new, message))
        elif new.trivial >= new.asserts:
            message = f"new test {new.name} only makes assertions that can never fail"
            findings.append(_finding("assertion-trivial", path, new, message))
    return findings


def python_test_integrity(
    base_root: Path,
    head_root: Path,
    changed: list[str],
    deleted: list[str],
    test_paths: list[str] | None = None,
) -> list[Finding]:
    """Kept for callers of Forge 0.1; same as check_tests on Python files."""
    return check_tests(base_root, head_root, changed, deleted)
