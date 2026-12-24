"""Banned-import findings land on the import statement, not on the first line naming the module.

A finding's snippet is part of how base and head findings are matched, so a docstring or
comment that mentions a banned module must not be taken for the import: otherwise a PR that
only edits that comment turns an import the base already had into a new finding.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from forge import codemodel, rulecheck, standards
from forge.findings import Finding, split_new


def _standards(banned: list[str]) -> standards.Standards:
    rule = {
        "id": "no-banned-imports",
        "title": "Banned import",
        "description": "Modules this repo doesn't use.",
        "rationale": "Kept out on purpose.",
        "severity": "block",
        "check": {"banned_imports": banned},
    }
    return standards.with_override("python", {"rules": [rule]})


def _check(tmp_path: Path, name: str, text: str, banned: list[str]) -> list[Finding]:
    root = tmp_path / "tree"
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return rulecheck.check(root, [name], _standards(banned))


def _lines(findings: list[Finding]) -> list[tuple[int, str, str]]:
    return [(f.line, f.snippet, f.message) for f in findings]


def test_docstring_naming_the_module_is_not_the_import(tmp_path: Path) -> None:
    text = '"""Reads the cache (pickle format)."""\nimport pickle\n'
    found = _check(tmp_path, "cache.py", text, ["pickle"])
    assert _lines(found) == [(2, "import pickle", "Banned import: imports pickle")]


def test_comment_naming_the_module_is_not_the_import(tmp_path: Path) -> None:
    text = "# subprocess is wrapped below\nimport os\nimport subprocess\n"
    found = _check(tmp_path, "run.py", text, ["subprocess"])
    assert _lines(found) == [(3, "import subprocess", "Banned import: imports subprocess")]


def test_editing_a_comment_does_not_make_an_existing_import_new(tmp_path: Path) -> None:
    base = _check(tmp_path / "base", "cache.py", "import pickle\n", ["pickle"])
    head_text = "# TODO: move off pickle\nimport pickle\n"
    head = _check(tmp_path / "head", "cache.py", head_text, ["pickle"])
    new, existing = split_new(base, head)
    assert new == []
    assert [f.line for f in existing] == [2]


def test_from_import_is_one_finding_on_its_line(tmp_path: Path) -> None:
    text = 'from subprocess import Popen, run\n\nrun(["ls"])\n'
    found = _check(tmp_path, "run.py", text, ["subprocess"])
    expected = (1, "from subprocess import Popen, run", "Banned import: imports subprocess")
    assert _lines(found) == [expected]


def test_banned_submodule_from_import_has_its_line(tmp_path: Path) -> None:
    text = "import sys\nfrom os import path, sep\n"
    found = _check(tmp_path, "paths.py", text, ["os.path"])
    assert _lines(found) == [(2, "from os import path, sep", "Banned import: imports os.path")]


def test_each_statement_is_its_own_finding(tmp_path: Path) -> None:
    text = "import pickle\n\n\ndef load() -> None:\n    import pickle  # again, lazily\n"
    found = _check(tmp_path, "cache.py", text, ["pickle"])
    assert [f.line for f in found] == [1, 5]


def test_unbanned_imports_give_nothing(tmp_path: Path) -> None:
    text = '"""Not pickle."""\nimport json\n'
    assert _check(tmp_path, "cache.py", text, ["pickle"]) == []


GO = '// Package fast uses unsafe for zero-copy.\npackage fast\n\nimport "unsafe" // speed\n'


def _fake_go(monkeypatch: pytest.MonkeyPatch, tokens: list[tuple[str, int]]) -> None:
    """Stand in for the Go grammar: the code model's imports and code tokens for GO."""

    def parse(path: str, text: str) -> codemodel.Module:
        return codemodel.Module(language="go", path=path, imports={"unsafe"})

    monkeypatch.setattr(codemodel, "parse", parse)
    monkeypatch.setattr(codemodel, "tokens", lambda path, text, normalize_names: tokens)


def _go_standards() -> standards.Standards:
    rule = {
        "id": "no-unsafe",
        "title": "No unsafe",
        "description": "d",
        "rationale": "r",
        "severity": "error",
        "check": {"banned_imports": ["unsafe"]},
    }
    return standards.with_override("go", {"rules": [rule]})


def test_go_comment_line_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_go(monkeypatch, [("package", 2), ("fast", 2), ("import", 4), ("S", 4)])
    (tmp_path / "fast.go").write_text(GO, encoding="utf-8")
    found = rulecheck.check(tmp_path, ["fast.go"], _go_standards())
    assert _lines(found) == [(4, 'import "unsafe" // speed', "No unsafe: imports unsafe")]


def test_go_without_tokens_keeps_the_first_mention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_go(monkeypatch, [])
    (tmp_path / "fast.go").write_text(GO, encoding="utf-8")
    found = rulecheck.check(tmp_path, ["fast.go"], _go_standards())
    assert [f.line for f in found] == [1]
