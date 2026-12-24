"""ESLint ``overrides[].files`` patterns with ``{a,b}`` braces match what ESLint matches.

minimatch expands braces before it matches; Forge's globs have no braces, so a per-file
ignore adopted from ``*.{test,spec}.ts`` used to match no path at all.
"""

import json
import subprocess
from pathlib import Path

import pytest

from forge import adopt, globs, lintconfig, lintignore, standards
from forge.findings import Finding

CALL = "@typescript-eslint/no-unsafe-call"


def _eslintrc(*files: str) -> str:
    return json.dumps({"overrides": [{"files": list(files), "rules": {CALL: "off"}}]})


def _patterns(*files: str) -> list[str]:
    configs = lintconfig.parse({".eslintrc.json": _eslintrc(*files)})
    return [s.pattern or "" for s in configs.settings if s.kind == "per-file-ignore"]


def _matches(path: str, patterns: list[str]) -> bool:
    return any(globs.match(path, p) for p in patterns)


def test_brace_alternatives_become_one_glob_each() -> None:
    assert _patterns("*.{test,spec}.ts") == ["**/*.test.ts", "**/*.spec.ts"]
    assert _patterns("src/**/*.{ts,tsx}") == ["src/**/*.ts", "src/**/*.tsx"]
    assert _patterns("{src,lib}/*.ts") == ["src/*.ts", "lib/*.ts"]


@pytest.mark.parametrize(
    ("files", "path", "matched"),
    [
        (("*.{test,spec}.ts",), "src/deep/a.spec.ts", True),
        (("*.{test,spec}.ts",), "a.test.ts", True),
        (("*.{test,spec}.ts",), "src/a.ts", False),
        (("src/**/*.{ts,tsx}",), "src/ui/view.tsx", True),
        (("src/**/*.{ts,tsx}",), "lib/view.tsx", False),
        (("{src,lib}/*.ts",), "lib/a.ts", True),
        (("*.test.ts",), "src/deep/a.test.ts", True),  # unchanged without braces
    ],
)
def test_expanded_patterns_match_what_eslint_matches(
    files: tuple[str, ...], path: str, matched: bool
) -> None:
    assert _matches(path, _patterns(*files)) is matched


@pytest.mark.parametrize(
    ("pattern", "want"),
    [
        ("{a,b{c,d}}x", ["ax", "bcx", "bdx"]),  # nested
        ("{a,b}{c,d}", ["ac", "ad", "bc", "bd"]),
        ("{,.}rc", ["rc", ".rc"]),  # an empty alternative
        ("*.{js,js}", ["*.js"]),  # duplicates once
        ("{a}{b,c}", ["{a}b", "{a}c"]),  # no comma: a plain brace
        ("x{1..3}", ["x{1..3}"]),  # ranges are kept as written
        ("{a,b", ["{a,b"]),  # unclosed
        ("\\{a,b}", ["\\{a,b}"]),  # escaped
        ("plain/*.ts", ["plain/*.ts"]),
    ],
)
def test_expand_braces(pattern: str, want: list[str]) -> None:
    assert lintconfig._expand_braces(pattern) == want


def test_a_pattern_that_explodes_is_malformed_not_expanded() -> None:
    configs = lintconfig.parse({".eslintrc.json": _eslintrc("{a,b}" * 9)})  # 512 patterns
    assert [f.status for f in configs.files] == ["malformed"]
    assert "over 256 patterns" in configs.files[0].note
    assert not configs.settings
    deep = lintconfig.parse({".eslintrc.json": _eslintrc("{a," * 70 + "b" + "}" * 70)})
    assert [f.status for f in deep.files] == ["malformed"]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_adopted_brace_ignore_drops_the_finding_eslint_allows(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".eslintrc.json").write_text(_eslintrc("*.{test,spec}.ts"), encoding="utf-8")
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "t@e.com"],
        ["config", "user.name", "t"],
        ["add", "-A"],
        ["commit", "-q", "-m", "init"],
    ):
        _git(repo, *args)
    proposal = adopt.propose(repo)
    doc = proposal.languages["typescript"].document(proposal.revision)
    adopted = standards.with_override("typescript", json.loads(json.dumps(doc)))
    for path, allowed in (("src/a.spec.ts", True), ("src/a.test.ts", True), ("src/a.ts", False)):
        finding = Finding(kind="lint", tool="eslint", code=CALL, path=path, line=1,
                          message="m", snippet="x")  # fmt: skip
        assert lintignore.allowed(finding, adopted) is allowed, path
