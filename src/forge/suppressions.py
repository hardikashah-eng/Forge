"""Inline suppressions a PR adds: comments and attributes that silence a linter, type
checker, scanner or coverage tool (``# noqa``, ``# type: ignore``, ``// eslint-disable``,
``//nolint``, ``#[allow(...)]``, ``NOLINT``, ``# nosec``, ``nosemgrep``, ``NOSONAR``…), and
lines added to scanner ignore files (``.semgrepignore``, ``.gitleaksignore``…).

Compliance and Security only see what the tools report, and the tools honour these
markers, so a PR can lower its own findings by adding one. This module lists them so a
person can check each has a reason. It reads git only and runs nothing from the trees.
The report is evidence: never scored, never gated, never in a scorecard's fingerprint.

A suppression counts as *added* only if the PR adds more of it than it removes, across
every file it changes: the same marker with the same codes, moved or re-indented, is not
new. See docs/suppressions.md.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import tokenize
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field

from forge import gitutil

SCHEMA = "forge.suppressions/v0"
MAX_BYTES = 1_000_000  # larger files are listed as skipped, not read
MAX_ROWS = 25  # rows in the Markdown table; the JSON has every one

Category = Literal["security", "lint", "type", "compiler", "coverage", "format"]
Scope = Literal["line", "next-line", "block", "file"]
CATEGORIES: tuple[Category, ...] = ("security", "lint", "type", "compiler", "coverage", "format")

PYTHON = frozenset({".py", ".pyi"})
JS = frozenset({".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"})
GO = frozenset({".go"})
RUST = frozenset({".rs"})
CPP = frozenset({".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".ipp", ".cu"})
C_LIKE = JS | GO | RUST | CPP | frozenset({".java", ".kt", ".cs", ".swift", ".scala", ".php"})
HASH_COMMENTS = PYTHON | frozenset({".sh", ".bash", ".rb", ".yml", ".yaml", ".toml", ".tf", ".hcl"})
CODE = C_LIKE | HASH_COMMENTS
HASH_NAMES = frozenset({"Dockerfile", "Containerfile", "Makefile"})

# Files whose every entry tells a scanner or tool to look away. Each added line is one entry.
IGNORE_FILES: dict[str, tuple[str, Category]] = {
    ".semgrepignore": ("semgrep", "security"),
    ".gitleaksignore": ("gitleaks", "security"),
    ".gitleaks.toml": ("gitleaks", "security"),
    ".trivyignore": ("trivy", "security"),
    ".trivyignore.yaml": ("trivy", "security"),
    "osv-scanner.toml": ("osv-scanner", "security"),
    ".snyk": ("snyk", "security"),
    ".bandit": ("bandit", "security"),
    ".eslintignore": ("eslint", "lint"),
    ".prettierignore": ("prettier", "format"),
}

_SECURITY_CODE = re.compile(r"^S\d|^B\d|^G\d|gosec|security|^cert-|unsafe", re.IGNORECASE)


@dataclass(frozen=True)
class Marker:
    id: str
    tool: str
    category: Category
    scope: Scope
    pattern: re.Pattern[str]
    exts: frozenset[str] = CODE
    takes_codes: bool = True  # False: the marker names no rule, so "blanket" doesn't apply
    in_code: bool = False  # True: a directive outside comments (#[allow], #pragma)
    kinds: tuple[tuple[str, Scope], ...] = ()  # the ``kind`` group's value → scope


def _m(pattern: str, flags: int = 0) -> re.Pattern[str]:
    return re.compile(pattern, flags)


_RUFF_CODES = r"[A-Z]+[0-9]*(?:\s*,\s*[A-Z]+[0-9]*)*"
_NAMES = r"[@\w./][@\w./:\-]*(?:[ \t]*,[ \t]*[@\w./][@\w./:\-]*)*"

MARKERS: tuple[Marker, ...] = (
    # Python
    Marker(
        "noqa-file",
        "ruff",
        "lint",
        "file",
        _m(rf"#\s*(?:ruff|flake8)\s*:\s*noqa\b(?:\s*:\s*(?P<codes>{_RUFF_CODES}))?"),
        PYTHON,
    ),
    Marker(
        "noqa",
        "ruff",
        "lint",
        "line",
        _m(rf"#\s*noqa\b(?:\s*:\s*(?P<codes>{_RUFF_CODES}))?"),
        PYTHON,
    ),
    Marker(
        "type-ignore",
        "mypy",
        "type",
        "line",
        _m(r"#\s*type\s*:\s*ignore\b(?:\[(?P<codes>[^\]]*)\])?"),
        PYTHON,
    ),
    Marker(
        "pyright-ignore",
        "pyright",
        "type",
        "line",
        _m(r"#\s*pyright\s*:\s*ignore\b(?:\[(?P<codes>[^\]]*)\])?"),
        PYTHON,
    ),
    Marker(
        "mypy-ignore-errors",
        "mypy",
        "type",
        "file",
        _m(r"#\s*mypy\s*:\s*ignore-errors\b"),
        PYTHON,
        takes_codes=False,
    ),
    Marker(
        "mypy-disable-error-code",
        "mypy",
        "type",
        "file",
        _m(r"#\s*mypy\s*:\s*disable-error-code\s*=\s*[\"']?(?P<codes>[\w\-]+(?:\s*,\s*[\w\-]+)*)"),
        PYTHON,
    ),
    Marker(
        "pylint-disable",
        "pylint",
        "lint",
        "line",
        _m(r"#\s*pylint\s*:\s*disable(?P<kind>-next)?\s*=\s*(?P<codes>[\w\-]+(?:\s*,\s*[\w\-]+)*)"),
        PYTHON,
        kinds=(("-next", "next-line"),),
    ),
    Marker(
        "nosec",
        "bandit",
        "security",
        "line",
        _m(r"#\s*nosec\b(?:\s*:?\s*(?P<codes>B\d+(?:\s*,\s*B\d+)*))?"),
        PYTHON,
    ),
    Marker(
        "pragma-no-cover",
        "coverage.py",
        "coverage",
        "block",
        _m(r"#\s*pragma\s*:\s*no\s*(?:cover|branch)\b"),
        PYTHON,
        takes_codes=False,
    ),
    Marker(
        "fmt",
        "formatter",
        "format",
        "line",
        _m(r"#\s*fmt\s*:\s*(?P<kind>off|skip)\b"),
        PYTHON,
        takes_codes=False,
        kinds=(("off", "block"),),
    ),
    # JavaScript and TypeScript
    Marker(
        "eslint-disable",
        "eslint",
        "lint",
        "block",
        _m(
            r"(?://|/\*)\s*eslint-disable(?P<kind>-next-line|-line)?(?![\w-])"
            rf"[ \t]*(?P<codes>{_NAMES})?"
        ),
        JS,
        kinds=(("-next-line", "next-line"), ("-line", "line")),
    ),
    Marker(
        "ts-ignore",
        "tsc",
        "type",
        "next-line",
        _m(r"//\s*@ts-(?P<kind>ignore|expect-error|nocheck)\b"),
        JS,
        takes_codes=False,
        kinds=(("nocheck", "file"),),
    ),
    Marker(
        "coverage-ignore",
        "istanbul",
        "coverage",
        "block",
        _m(r"/\*\s*(?:istanbul|c8|v8)\s+ignore\b"),
        JS,
        takes_codes=False,
    ),
    Marker(
        "prettier-ignore",
        "prettier",
        "format",
        "next-line",
        _m(r"(?://|/\*)\s*prettier-ignore\b"),
        JS,
        takes_codes=False,
    ),
    # Go
    Marker(
        "nolint",
        "golangci-lint",
        "lint",
        "line",
        _m(r"//\s*nolint\b(?::(?P<codes>[\w\-]+(?:,[\w\-]+)*))?"),
        GO,
    ),
    Marker(
        "lint-ignore",
        "staticcheck",
        "lint",
        "next-line",
        _m(r"//\s*lint:(?P<kind>file-)?ignore\s+(?P<codes>[\w,]+)"),
        GO,
        kinds=(("file-", "file"),),
    ),
    Marker(
        "gosec-nosec",
        "gosec",
        "security",
        "line",
        _m(r"//\s*#?nosec\b(?:\s+(?P<codes>G\d+(?:[\s,]+G\d+)*))?"),
        GO,
    ),
    # Rust
    Marker(
        "allow",
        "rustc",
        "lint",
        "block",
        _m(
            r"#(?P<kind>!)?\[\s*(?:allow|expect)\s*\(\s*(?P<codes>[\w:]+(?:\s*,\s*[\w:]+)*)\s*\)\s*\]"
        ),
        RUST,
        in_code=True,
        kinds=(("!", "file"),),
    ),
    # C and C++
    Marker(
        "nolint-cpp",
        "clang-tidy",
        "lint",
        "line",
        _m(r"\bNOLINT(?P<kind>NEXTLINE|BEGIN)?\b(?:\((?P<codes>[^)]*)\))?"),
        CPP,
        kinds=(("NEXTLINE", "next-line"), ("BEGIN", "block")),
    ),
    Marker(
        "pragma-diagnostic",
        "compiler",
        "compiler",
        "block",
        _m(r"#\s*pragma\s+(?:GCC|clang)\s+diagnostic\s+ignored\s+\"(?P<codes>[^\"]+)\""),
        CPP,
        in_code=True,
    ),
    Marker(
        "pragma-warning",
        "msvc",
        "compiler",
        "block",
        _m(r"#\s*pragma\s+warning\s*\(\s*disable\s*:\s*(?P<codes>[\d\s]+)\)"),
        CPP,
        in_code=True,
    ),
    Marker(
        "cppcheck-suppress",
        "cppcheck",
        "lint",
        "next-line",
        _m(r"cppcheck-suppress\s+(?P<codes>[\w.\-]+)"),
        CPP,
    ),
    Marker(
        "lcov-excl",
        "lcov",
        "coverage",
        "line",
        _m(r"\bLCOV_EXCL_(?P<kind>LINE|START|BR_LINE|BR_START)\b"),
        CPP,
        takes_codes=False,
        kinds=(("START", "block"), ("BR_START", "block")),
    ),
    Marker(
        "coverity",
        "coverity",
        "security",
        "next-line",
        _m(r"\bcoverity\[(?P<codes>[\w\-:]+)\]"),
        CPP,
    ),
    # Scanners, in any code file
    Marker(
        "nosemgrep",
        "semgrep",
        "security",
        "line",
        _m(r"\bnosemgrep\b(?:\s*:\s*(?P<codes>[\w.\-]+(?:\s*,\s*[\w.\-]+)*))?"),
    ),
    Marker("nosonar", "sonarqube", "security", "line", _m(r"\bNOSONAR\b"), takes_codes=False),
    Marker("codeql", "codeql", "security", "line", _m(r"\b(?:codeql|lgtm)\[(?P<codes>[^\]]+)\]")),
    Marker(
        "gitleaks-allow",
        "gitleaks",
        "security",
        "line",
        _m(r"\bgitleaks:allow\b"),
        takes_codes=False,
    ),
    Marker(
        "detect-secrets",
        "detect-secrets",
        "security",
        "line",
        _m(r"\bpragma:\s*allowlist\s+(?:nextline\s+)?secret\b"),
        takes_codes=False,
    ),
    Marker(
        "trivy-ignore", "trivy", "security", "next-line", _m(r"\btrivy:ignore:(?P<codes>[\w\-]+)")
    ),
    Marker("tfsec-ignore", "tfsec", "security", "line", _m(r"\btfsec:ignore:(?P<codes>[\w\-]+)")),
    Marker(
        "checkov-skip", "checkov", "security", "next-line", _m(r"\bcheckov:skip=(?P<codes>[\w\-]+)")
    ),
)


class Suppression(BaseModel):
    path: str
    line: int
    marker: str
    tool: str
    category: Category
    scope: Scope
    codes: list[str] = Field(default_factory=list)
    blanket: bool = False  # the marker takes rule codes but names none: it silences everything
    reason: str | None = None  # text that follows the marker in the same comment
    text: str


class Report(BaseModel):
    schema_version: str = SCHEMA
    base: str
    head: str
    added: list[Suppression] = Field(default_factory=list)
    removed: int = 0  # suppressions the PR takes away (net, by marker and codes)
    moved: int = 0  # suppressions on added lines that only replace one removed elsewhere
    files_scanned: int = 0
    skipped: list[str] = Field(default_factory=list)  # too large, binary or unreadable
    fingerprint: str = ""

    def by_category(self) -> dict[str, int]:
        counts = Counter(s.category for s in self.added)
        return {c: counts[c] for c in CATEGORIES if counts[c]}


@dataclass(frozen=True)
class _Hit:
    path: str
    line: int
    marker: Marker
    scope: Scope
    codes: tuple[str, ...]
    reason: str | None
    text: str

    @property
    def key(self) -> tuple[str, tuple[str, ...]]:
        return (self.marker.id, self.codes)


def _codes(raw: str | None, marker: Marker) -> tuple[str, ...]:
    if not raw:
        return ()
    parts = re.split(r"[,\s]+", raw.strip())
    if marker.id in ("noqa", "noqa-file", "nosec", "gosec-nosec"):
        parts = [p.upper() for p in parts]
    return tuple(sorted({p for p in parts if p}))


def _reason(text: str) -> str | None:
    """Words a person wrote after the marker, e.g. ``# noqa: S310 - fixed host``."""
    cleaned = re.sub(r"^[\s\-–—:;,/*#]+", "", text)
    cleaned = re.sub(r"(\*/|-->)\s*$", "", cleaned).strip()
    return cleaned[:160] if len(re.findall(r"[A-Za-z]", cleaned)) >= 3 else None


def _comment_start(line: str, ext: str, name: str) -> int | None:
    """Column where the line's comment starts, skipping quoted strings (a heuristic)."""
    leaders: tuple[str, ...] = ("//", "/*") if ext in C_LIKE else ("#",)
    if ext == ".php":
        leaders = ("//", "/*", "#")
    quotes = '"`' if ext in RUST else "\"'`"  # Rust's 'a lifetimes aren't strings
    if ext not in C_LIKE and name not in HASH_NAMES and ext not in HASH_COMMENTS:
        return None
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in quotes:
            quote = ch
        elif any(line.startswith(lead, i) for lead in leaders):
            return i
        i += 1
    return None


def _python_comments(text: str) -> dict[int, int] | None:
    """Line number → column of its comment, from Python's tokenizer; None if it can't parse."""
    found: dict[int, int] = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                found.setdefault(tok.start[0], tok.start[1])
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    return found


def scan(path: str, text: str) -> list[_Hit]:
    """Every suppression marker in one file's text."""
    name = PurePosixPath(path).name
    if name in IGNORE_FILES:
        return _ignore_file(path, text)
    ext = PurePosixPath(path).suffix.lower()
    if name in HASH_NAMES:
        ext = ".sh"
    markers = [m for m in MARKERS if ext in m.exts]
    if not markers:
        return []
    comments = _python_comments(text) if ext in PYTHON else None
    hits: list[_Hit] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if comments is not None:
            start = comments.get(number)
        else:
            start = _comment_start(line, ext, name)
        found: list[tuple[int, int, Marker, re.Match[str]]] = []
        for marker in markers:
            if marker.in_code:
                region, offset = (line if start is None else line[:start]), 0
            elif start is None:
                continue
            else:
                region, offset = line[start:], start
            found += [(offset + m.start(), offset + m.end(), marker, m) for m in
                      marker.pattern.finditer(region)]  # fmt: skip
        found.sort(key=lambda f: (f[0], f[2].id))
        for i, (_, end, marker, match) in enumerate(found):
            stop = found[i + 1][0] if i + 1 < len(found) else len(line)
            kind = match.groupdict().get("kind")
            scope = dict(marker.kinds).get(kind or "", marker.scope)
            if marker.id == "pylint-disable" and not kind and not line[: found[i][0]].strip():
                scope = "block"  # on a line of its own it lasts to the end of the block
            codes = _codes(match.groupdict().get("codes"), marker)
            hits.append(_Hit(path, number, marker, scope, codes,
                             _reason(line[end:stop]), line.strip()[:200]))  # fmt: skip
    return hits


def _ignore_file(path: str, text: str) -> list[_Hit]:
    tool, category = IGNORE_FILES[PurePosixPath(path).name]
    marker = Marker(f"ignore-file:{PurePosixPath(path).name}", tool, category, "file",
                    re.compile(""), frozenset(), takes_codes=False)  # fmt: skip
    hits = []
    for number, line in enumerate(text.splitlines(), start=1):
        entry = line.strip()
        if entry and not entry.startswith(("#", "//", ";")):
            hits.append(_Hit(path, number, marker, "file", (entry[:120],), None, entry[:200]))
    return hits


def _read(repo: Path, rev: str, path: str) -> str | None:
    """A file's text at a revision; None if absent. Raises ValueError if it can't be read."""
    if not gitutil.exists_at(repo, rev, path):
        return None
    proc = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"{rev}:{path}"],
                          capture_output=True, check=False)  # fmt: skip
    data = proc.stdout
    if proc.returncode != 0:
        raise ValueError("unreadable")
    if len(data) > MAX_BYTES:
        raise ValueError("too large")
    if b"\x00" in data[:8192]:
        raise ValueError("binary")
    return data.decode("utf-8", errors="replace")


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _added_lines(repo: Path, base: str, head: str) -> dict[str, set[int]]:
    out = gitutil.run_git(
        repo, "-c", "core.quotepath=off", "diff", "--no-renames", "-U0", "--no-color", base, head
    )
    added: dict[str, set[int]] = {}
    path: str | None = None
    for line in out.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif path is not None and (match := _HUNK.match(line)):
            start, length = int(match[1]), int(match[2] or "1")
            added.setdefault(path, set()).update(range(start, start + length))
    return added


def collect(repo: Path, base: str, head: str = "HEAD", merge_base: bool = True) -> Report:
    """The suppressions a PR adds between ``base`` (or its merge base) and ``head``."""
    repo = repo.resolve()
    head_sha = gitutil.resolve(repo, head)
    base_sha = gitutil.resolve(repo, base)
    if merge_base:
        base_sha = gitutil.merge_base(repo, base_sha, head_sha)
    paths = sorted(set(gitutil.changed_files(repo, base_sha, head_sha))
                   | set(gitutil.deleted_files(repo, base_sha, head_sha)))  # fmt: skip
    report = Report(base=base_sha, head=head_sha)
    before: list[_Hit] = []
    after: list[_Hit] = []
    for path in paths:
        try:
            old, new = _read(repo, base_sha, path), _read(repo, head_sha, path)
        except ValueError as exc:
            report.skipped.append(f"{path} ({exc})")
            continue
        report.files_scanned += 1
        before += scan(path, old) if old is not None else []
        after += scan(path, new) if new is not None else []
    return _compare(report, before, after, _added_lines(repo, base_sha, head_sha))


def _compare(report: Report, before: list[_Hit], after: list[_Hit],
             added_lines: dict[str, set[int]]) -> Report:  # fmt: skip
    old = Counter(h.key for h in before)
    new = Counter(h.key for h in after)
    spare = {key: new[key] - old[key] for key in new if new[key] > old[key]}
    report.removed = sum(old[key] - new[key] for key in old if old[key] > new[key])
    for hit in sorted(after, key=lambda h: (h.path, h.line, h.marker.id, h.codes)):
        if hit.line not in added_lines.get(hit.path, set()):
            continue
        if spare.get(hit.key, 0) <= 0:
            report.moved += 1
            continue
        spare[hit.key] -= 1
        category = hit.marker.category
        if category != "security" and any(_SECURITY_CODE.search(c) for c in hit.codes):
            category = "security"
        report.added.append(Suppression(
            path=hit.path, line=hit.line, marker=hit.marker.id, tool=hit.marker.tool,
            category=category, scope=hit.scope, codes=list(hit.codes),
            blanket=hit.marker.takes_codes and not hit.codes, reason=hit.reason, text=hit.text,
        ))  # fmt: skip
    body = report.model_dump(exclude={"fingerprint"})
    report.fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return report


def summary(report: Report) -> str:
    """One line, e.g. ``3 added (1 security, 2 lint); 1 blanket; 2 without a reason``."""
    if not report.added:
        return f"none added ({report.removed} removed)"
    cats = ", ".join(f"{n} {c}" for c, n in report.by_category().items())
    blanket = sum(1 for s in report.added if s.blanket)
    unexplained = sum(1 for s in report.added if not s.reason)
    return (f"{len(report.added)} added ({cats}); {blanket} blanket; "
            f"{unexplained} without a reason; {report.removed} removed")  # fmt: skip


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("`", "'")


def reviewable(report: Report) -> list[Suppression]:
    """The added suppressions a reviewer should look at: all but formatter markers
    (``# fmt: skip``, ``prettier-ignore``), which hide layout, not findings."""
    return [s for s in report.added if s.category != "format"]


def markdown(report: Report) -> str:
    """The scorecard section; empty when the PR adds nothing but formatter markers."""
    shown = reviewable(report)
    if not shown:
        return ""
    rows = sorted(shown, key=lambda s: (CATEGORIES.index(s.category), s.path, s.line))
    lines = [
        "\n### Suppressions added (informational)\n",
        f"This PR adds **{len(rows)}** inline suppression(s) that hide findings from "
        "linters, type checkers or scanners, so Compliance and Security can't see what they "
        "silence. Not scored or gated; check each one has a reason. "
        f"Summary: {summary(report)}.\n",
        "| Where | Marker | Silences | Rules | Reason |",
        "|---|---|---|---|---|",
    ]
    for s in rows[:MAX_ROWS]:
        rules = "**all** (blanket)" if s.blanket else _cell(", ".join(s.codes)) or "n/a"
        reason = _cell(s.reason) if s.reason else "none given"
        lines.append(f"| `{s.path}:{s.line}` | {s.marker} ({s.tool}, {s.scope}) | "
                     f"{s.category} | {rules} | {reason} |")  # fmt: skip
    if len(rows) > MAX_ROWS:
        lines.append(f"\n…and {len(rows) - MAX_ROWS} more (`forge suppressions --json`).")
    formatting = len(report.added) - len(rows)
    if formatting:
        lines.append(f"\n{formatting} formatter marker(s) (`fmt: skip`, `prettier-ignore`…) "
                     "not listed; they hide layout, not findings.")  # fmt: skip
    if report.skipped:
        lines.append(f"\nNot read: {', '.join(report.skipped[:10])}.")
    return "\n".join(lines) + "\n"
