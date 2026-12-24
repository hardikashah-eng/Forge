"""Suppressions: inline markers a PR adds that silence linters, type checkers and scanners."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from forge import cli, suppressions
from forge.mcp_tools import suppressions as mcp_suppressions
from tests.test_compliance import _commit, _repo

PY_BASE = "import subprocess\n\n\ndef run(cmd):\n    return subprocess.run(cmd)\n"


def _hits(path: str, text: str) -> list[tuple[int, str, str, tuple[str, ...], str | None]]:
    return [
        (h.line, h.marker.id, h.scope, h.codes, h.reason) for h in suppressions.scan(path, text)
    ]


@pytest.mark.parametrize(
    ("path", "line", "expected"),
    [
        ("a.py", "x = f()  # noqa: S310 - fixed host", ("noqa", "line", ("S310",), "fixed host")),
        ("a.py", "x = f()  # noqa", ("noqa", "line", (), None)),
        ("a.py", "# ruff: noqa", ("noqa-file", "file", (), None)),
        (
            "a.py",
            "y = g()  # type: ignore[attr-defined]",
            ("type-ignore", "line", ("attr-defined",), None),
        ),
        ("a.py", "# mypy: ignore-errors", ("mypy-ignore-errors", "file", (), None)),
        (
            "a.py",
            "# pylint: disable=too-many-args",
            ("pylint-disable", "block", ("too-many-args",), None),
        ),
        (
            "a.py",
            "x = 1  # pylint: disable-next=foo",
            ("pylint-disable", "next-line", ("foo",), None),
        ),
        ("a.py", "os.system(c)  # nosec B605", ("nosec", "line", ("B605",), None)),
        ("a.py", "def f():  # pragma: no cover", ("pragma-no-cover", "block", (), None)),
        ("a.py", "x = [1,2]  # fmt: off", ("fmt", "block", (), None)),
        (
            "a.ts",
            "// eslint-disable-next-line no-console -- debug only",
            ("eslint-disable", "next-line", ("no-console",), "debug only"),
        ),
        ("a.ts", "/* eslint-disable */", ("eslint-disable", "block", (), None)),
        (
            "a.tsx",
            "// eslint-disable-next-line -- why not",
            ("eslint-disable", "next-line", (), "why not"),
        ),
        ("a.ts", "// @ts-nocheck", ("ts-ignore", "file", (), None)),
        ("a.js", "// @ts-expect-error", ("ts-ignore", "next-line", (), None)),
        (
            "a.go",
            "x := f() //nolint:gosec,errcheck // fixed path",
            ("nolint", "line", ("errcheck", "gosec"), "fixed path"),
        ),
        (
            "a.go",
            "//lint:file-ignore SA1019 old api",
            ("lint-ignore", "file", ("SA1019",), "old api"),
        ),
        ("a.go", "exec.Command(c) // #nosec G204", ("gosec-nosec", "line", ("G204",), None)),
        ("a.rs", "#![allow(clippy::all)]", ("allow", "file", ("clippy::all",), None)),
        (
            "a.rs",
            "#[allow(unsafe_code, dead_code)]",
            ("allow", "block", ("dead_code", "unsafe_code"), None),
        ),
        (
            "a.cpp",
            "int x;  // NOLINT(cert-err58-cpp)",
            ("nolint-cpp", "line", ("cert-err58-cpp",), None),
        ),
        ("a.cpp", "// NOLINTBEGIN", ("nolint-cpp", "block", (), None)),
        (
            "a.h",
            '#pragma GCC diagnostic ignored "-Wunused"',
            ("pragma-diagnostic", "block", ("-Wunused",), None),
        ),
        ("a.cpp", "#pragma warning(disable: 4996)", ("pragma-warning", "block", ("4996",), None)),
        (
            "a.cpp",
            "// cppcheck-suppress misra-c2012-11.3",
            ("cppcheck-suppress", "next-line", ("misra-c2012-11.3",), None),
        ),
        ("a.c", "f(); // LCOV_EXCL_LINE", ("lcov-excl", "line", (), None)),
        (
            "a.py",
            "q = h()  # nosemgrep: python.lang.security.audit",
            ("nosemgrep", "line", ("python.lang.security.audit",), None),
        ),
        ("a.java", "String k = key(); // NOSONAR", ("nosonar", "line", (), None)),
        (
            "a.js",
            "eval(x); // codeql[js/code-injection]",
            ("codeql", "line", ("js/code-injection",), None),
        ),
        ("a.py", 'TOKEN = "x"  # gitleaks:allow', ("gitleaks-allow", "line", (), None)),
        ("a.py", 'KEY = "x"  # pragma: allowlist secret', ("detect-secrets", "line", (), None)),
        (
            "main.tf",
            "# tfsec:ignore:aws-s3-enable-bucket-logging",
            ("tfsec-ignore", "line", ("aws-s3-enable-bucket-logging",), None),
        ),
        (
            "Dockerfile",
            "# trivy:ignore:AVD-DS-0002",
            ("trivy-ignore", "next-line", ("AVD-DS-0002",), None),
        ),
        (
            "ci.yaml",
            "# checkov:skip=CKV_AWS_20 public site",
            ("checkov-skip", "next-line", ("CKV_AWS_20",), "public site"),
        ),
    ],
)
def test_each_marker(path: str, line: str, expected: tuple[Any, ...]) -> None:
    assert _hits(path, line + "\n") == [(1, *expected)]


def test_markers_in_strings_and_docs_are_not_suppressions() -> None:
    python = 's = "# noqa"\nt = """\n# type: ignore\n"""\n'
    assert _hits("a.py", python) == []
    assert _hits("a.ts", 'const s = "// @ts-ignore";\n') == []
    assert _hits("a.go", "s := `//nolint`\n") == []
    assert _hits("README.md", "Use `# nosemgrep` sparingly\n") == []
    assert _hits("a.rs", "fn f<'a>(x: &'a str) {} // NOSONAR\n") == [
        (1, "nosonar", "line", (), None)
    ]


def test_two_markers_on_one_line_keep_their_own_reasons() -> None:
    line = "x = f()  # type: ignore[misc]  # noqa: E501 - long url\n"
    assert _hits("a.py", line) == [
        (1, "type-ignore", "line", ("misc",), None),
        (1, "noqa", "line", ("E501",), "long url"),
    ]


def test_broken_python_still_scanned() -> None:
    assert _hits("a.py", "def f(:\n    x = 1  # noqa\n") == [(2, "noqa", "line", (), None)]


def test_ignore_file_entries() -> None:
    text = "# reviewed in #12\nabc123:src/key.pem:generic-api-key:4\n\n"
    assert _hits(".gitleaksignore", text) == [
        (2, "ignore-file:.gitleaksignore", "file", ("abc123:src/key.pem:generic-api-key:4",), None)
    ]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repo(tmp_path)


def test_collect_counts_only_what_the_pr_adds(repo: Path) -> None:
    base = _commit(repo, {
        "app/run.py": PY_BASE.replace("(cmd)\n", "(cmd)  # noqa: S603\n", 1),
        "app/old.py": "x = 1  # type: ignore\n",
        "web/a.ts": "export const a = 1;\n",
    }, "base")  # fmt: skip
    head = _commit(repo, {
        # the line with the existing noqa is rewritten: the noqa isn't new
        "app/run.py": PY_BASE.replace("(cmd)\n", "(cmd, check=False)  # noqa: S603\n", 1),
        # the type: ignore moves to another file: not new
        "app/old.py": None,
        "app/new.py": "x = 1  # type: ignore\nimport os\nos.system(c)  # nosec\n",
        "web/a.ts": "// eslint-disable-next-line no-eval -- legacy\nexport const a = eval('1');\n",
        ".semgrepignore": "vendor/\n",
    }, "head")  # fmt: skip
    report = suppressions.collect(repo, base, head)
    found = [(s.path, s.line, s.marker, s.category, s.blanket) for s in report.added]
    assert found == [
        (".semgrepignore", 1, "ignore-file:.semgrepignore", "security", False),
        ("app/new.py", 3, "nosec", "security", True),
        ("web/a.ts", 1, "eslint-disable", "lint", False),
    ]
    assert report.moved == 2 and report.removed == 0
    assert report.by_category() == {"security": 2, "lint": 1}
    assert report.base == base and report.head == head
    assert report.added[2].reason == "legacy"


def test_security_rule_codes_raise_a_lint_marker_to_security(repo: Path) -> None:
    base = _commit(repo, {"a.py": PY_BASE}, "base")
    head = _commit(repo, {"a.py": PY_BASE.replace("(cmd)\n", "(cmd)  # noqa: S603\n")}, "head")
    (added,) = suppressions.collect(repo, base, head).added
    assert (added.marker, added.category, added.codes) == ("noqa", "security", ["S603"])


def test_removed_suppressions_and_unreadable_files(repo: Path) -> None:
    base = _commit(repo, {"a.py": "x = 1  # noqa\ny = 2  # noqa\n"}, "base")
    (repo / "blob.py").write_bytes(b"\x00\x01# noqa\n")
    head = _commit(repo, {"a.py": "x = 1\ny = 2  # noqa\n"}, "head")
    report = suppressions.collect(repo, base, head)
    assert report.added == [] and report.removed == 1
    assert report.skipped == ["blob.py (binary)"]
    assert suppressions.summary(report) == "none added (1 removed)"
    assert suppressions.markdown(report) == ""


def test_formatter_markers_alone_show_no_section(repo: Path) -> None:
    base = _commit(repo, {"a.py": "x = 1\n", "b.ts": "export const b = 1;\n"}, "base")
    head = _commit(repo, {"a.py": "x = [1,2]  # fmt: skip\n",
                          "b.ts": "// prettier-ignore\nexport const b = 1;\n"}, "head")  # fmt: skip
    report = suppressions.collect(repo, base, head)
    assert [s.marker for s in report.added] == ["fmt", "prettier-ignore"]
    assert suppressions.reviewable(report) == [] and suppressions.markdown(report) == ""
    head2 = _commit(repo, {"a.py": "x = [1,2]  # fmt: skip\ny = f()  # noqa: F821\n"}, "more")
    text = suppressions.markdown(suppressions.collect(repo, base, head2))
    assert "**1**" in text and "2 formatter marker(s)" in text and "fmt (" not in text


def test_report_is_deterministic(repo: Path) -> None:
    base = _commit(repo, {"a.py": "x = 1\n"}, "base")
    head = _commit(repo, {"a.py": "x = 1  # noqa\n"}, "head")
    first = suppressions.collect(repo, base, head)
    assert first.fingerprint == suppressions.collect(repo, base, head).fingerprint
    assert len(first.fingerprint) == 64


def test_markdown_table_and_cap(repo: Path) -> None:
    base = _commit(repo, {"a.py": ""}, "base")
    body = "".join(f"x{i} = {i}  # noqa: E{i:03d}\n" for i in range(30))
    head = _commit(repo, {"a.py": body + "y = 1  # nosec\n"}, "head")
    text = suppressions.markdown(suppressions.collect(repo, base, head))
    assert "### Suppressions added (informational)" in text
    assert "**31**" in text and "…and 6 more" in text
    rows = [line for line in text.splitlines() if line.startswith("| `")]
    assert len(rows) == suppressions.MAX_ROWS
    assert rows[0].startswith("| `a.py:31` | nosec (bandit, line) | security | **all** (blanket)")


def test_cli_report_and_fail_on(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _commit(repo, {"a.py": PY_BASE}, "base")
    head = _commit(repo, {"a.py": PY_BASE.replace("(cmd)\n", "(cmd)  # nosec\n")}, "head")
    args = ["suppressions", "--repo", str(repo), "--base", base, "--head", head]
    assert cli.main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == suppressions.SCHEMA
    assert [s["marker"] for s in data["added"]] == ["nosec"]
    assert cli.main(args) == 0
    assert "Suppressions added" in capsys.readouterr().out
    assert cli.main([*args, "--fail-on", "security"]) == 1
    assert cli.main([*args, "--fail-on", "blanket"]) == 1
    capsys.readouterr()
    clean = ["suppressions", "--repo", str(repo), "--base", head, "--head", head]
    assert cli.main([*clean, "--fail-on", "any"]) == 0
    assert "none added" in capsys.readouterr().out
    assert cli.main([*args[:-4], "--base", "no-such-ref"]) == 2


def test_scorecard_section_is_never_scored(repo: Path, capsys: pytest.CaptureFixture[str],
                                           tmp_path: Path) -> None:  # fmt: skip
    base = _commit(repo, {"a.py": "x = 1\n"}, "base")
    head = _commit(repo, {"a.py": "x = 1  # type: ignore\n"}, "head")
    args = ["score", "--repo", str(repo), "--base", base, "--head", head, "--only", "scope"]
    out = tmp_path / "card.md"
    cli.main([*args, "--json", "--markdown-out", str(out)])
    with_section = json.loads(capsys.readouterr().out)
    assert "Suppressions added" in out.read_text(encoding="utf-8")
    cli.main([*args, "--json", "--no-suppressions"])
    assert json.loads(capsys.readouterr().out)["fingerprint"] == with_section["fingerprint"]
    cli.main([*args, "--no-suppressions"])
    assert "Suppressions added" not in capsys.readouterr().out


class _Server:
    def __init__(self) -> None:
        self.tools: dict[str, Callable[..., Any]] = {}

    def tool(self) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def add(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.tools[fn.__name__] = fn
            return fn

        return add


def test_mcp_tool(repo: Path) -> None:
    server = _Server()
    mcp_suppressions.register(cast(Any, server))
    assert set(server.tools) == set(mcp_suppressions.TOOLS)
    base = _commit(repo, {"a.go": "package a\n"}, "base")
    head = _commit(repo, {"a.go": "package a\n\nvar x = f() //nolint\n"}, "head")
    result = server.tools["suppression_report"](str(repo), base, head)
    assert result["by_category"] == {"lint": 1}
    assert result["added"][0]["blanket"] is True
    assert result["markdown"].startswith("\n### Suppressions added")
