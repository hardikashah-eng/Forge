"""SZZ: trace a bug fix back to the commits that last touched the lines it changed.

The outcome ledger (``forge.outcomes``) picks the fixes and maps commits to PRs; this module
does the per-fix work, from git alone:

1. **Which lines a fix changed.** ``git diff -U0 -w -M`` between the fix's first parent and
   the fix, so whitespace-only edits and renamed files never count. Only code files count
   (the ledger's suffixes); test files, deleted files, blank lines and comment lines are
   skipped, and so is a fix that touches more than ``max_files`` code files (a sweep, not a
   fix).
2. **Which of those were refactoring, not the fix.** A deleted line whose text the same fix
   adds back anywhere is a move; a hunk whose only change is renaming identifiers (old name
   gone from the new file, new name absent from the old one) is a rename. Neither is blamed.
   This is the detectable part of RA-SZZ (Neto, Costa and Kulesza, SANER 2018), without its
   Java-only refactoring detector.
3. **Who last touched them.** ``git blame -w -M -C --first-parent`` at the fix's parent, so
   blame looks through whitespace changes and through code moved within or between files to
   the PR that wrote the line (AG-SZZ, Kim et al., ASE 2006, plus move detection), and lands
   on first-parent commits, the merged PRs.

Everything is deterministic: git output is parsed in a fixed order and every collection is
sorted, and :func:`digest` hashes a list of links so two runs can be compared.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import keyword
import math
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel

Reason = Literal["title", "fixes-issue", "bug-issue", "revert"]

# "Fixes #12", "fixed owner/repo#12", "Resolves: #12": GitHub's closing keywords.
_CLOSES = re.compile(
    r"\b(fix(?:e[sd])?|close[sd]?|resolve[sd]?)\b:?\s+(?:[\w.-]+/[\w.-]+)?#(\d+)", re.IGNORECASE
)
_HASH_COMMENT = re.compile(r"^\s*#")  # Python
_SLASH_COMMENT = re.compile(r"^\s*(//|/\*|\*/|\*(\s|$))")  # C family, Go, Rust, TypeScript
_TOKEN = re.compile(r"[A-Za-z_]\w*|\d[\w.]*|\S")
_IDENT = re.compile(r"[A-Za-z_]\w*")
_KEYWORDS = frozenset(keyword.kwlist) | {
    "true", "false", "null", "nil", "undefined", "this", "self", "func", "fn", "let", "const",
    "var", "new", "delete", "switch", "case", "default", "struct", "enum", "impl", "match",
    "mut", "pub", "static", "void", "int", "long", "char", "bool", "auto", "typeof",
}  # fmt: skip
_TEST_DIRS = frozenset({"test", "tests", "testing", "__tests__", "testdata", "spec", "specs"})
_TEST_NAME = re.compile(
    r"^(test_.*\.py|.*_test\.(py|go|rs|cc|cpp)|conftest\.py|.*\.(test|spec)\.(ts|tsx|js|jsx)"
    r"|.*_(unit)?tests?\.(c|cc|cpp|cxx))$"
)


@dataclass(frozen=True, order=True)
class Line:
    """A line a fix deleted or changed, numbered at the fix's first parent."""

    path: str
    line: int
    text: str


@dataclass(frozen=True, order=True)
class Origin:
    """Where ``git blame`` says a line came from."""

    sha: str
    path: str
    line: int


class Link(BaseModel):
    """One blamed line: ``target`` introduced a line that the bug fix ``fix`` changed."""

    fix: str
    fix_pr: str
    fix_title: str
    fix_time: int
    reason: Reason
    target: str
    target_pr: str
    target_title: str
    target_time: int
    lag_days: float
    path: str  # at the fix's parent
    line: int
    text: str
    origin_path: str  # where blame traced the line to, in ``target``
    origin_line: int


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotePath=false", *args],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


def issue_reason(message: str, bug_issues: Iterable[int] = ()) -> Reason | None:
    """Why a PR's own message marks it as a fix, or None.

    A fix keyword naming an issue (``Fixes #12``) is a fix; a close or resolve keyword is only
    a fix when the issue is in ``bug_issues`` (issues labelled as bugs, fetched elsewhere).
    """
    bugs = set(bug_issues)
    reason: Reason | None = None
    for match in _CLOSES.finditer(message):
        if int(match.group(2)) in bugs:
            return "bug-issue"
        if match.group(1).lower().startswith("fix"):
            reason = "fixes-issue"
    return reason


def is_test_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return bool(set(p.lower() for p in parts[:-1]) & _TEST_DIRS) or bool(
        _TEST_NAME.match(parts[-1] if parts else "")
    )


def is_comment(path: str, text: str) -> bool:
    if path.endswith(".py"):
        return bool(_HASH_COMMENT.match(text))
    return bool(_SLASH_COMMENT.match(text))


def _norm(text: str) -> str:
    return " ".join(text.split())


@dataclass
class _Hunk:
    start: int  # first deleted line, at the old side
    removed: list[str]
    added: list[str]


@dataclass
class _File:
    old: str | None
    new: str | None
    hunks: list[_Hunk]


def _parse_diff(diff: str) -> list[_File]:
    files: list[_File] = []
    current: _File | None = None
    hunk: _Hunk | None = None
    for row in diff.splitlines():
        if row.startswith("diff --git "):
            current = _File(None, None, [])
            files.append(current)
            hunk = None
        elif current is None:
            continue
        elif row.startswith("--- ") and hunk is None:
            current.old = None if row[4:] == "/dev/null" else row[6:]
        elif row.startswith("+++ ") and hunk is None:
            current.new = None if row[4:] == "/dev/null" else row[6:]
        elif row.startswith("@@"):
            old = row.split()[1].lstrip("-")
            start, _, count = old.partition(",")
            # "-5,0" is an insertion after line 5: nothing deleted
            hunk = _Hunk(int(start) if count != "0" else 0, [], [])
            current.hunks.append(hunk)
        elif hunk is not None and row.startswith("-"):
            hunk.removed.append(row[1:])
        elif hunk is not None and row.startswith("+"):
            hunk.added.append(row[1:])
    return files


def _identifiers(text: str) -> set[str]:
    return set(_IDENT.findall(text))


def rename_only(removed: list[str], added: list[str], old_names: set[str],
                new_names: set[str]) -> bool:  # fmt: skip
    """True when ``added`` is ``removed`` with identifiers renamed one-to-one, and each rename
    is a real one: the old name is gone from the new file and the new name wasn't in the old
    file. Switching to another existing variable (``return total`` to ``return subtotal``) is
    a change in behaviour, not a rename, and stays blamed."""
    if not removed or len(removed) != len(added):
        return False
    forward: dict[str, str] = {}
    backward: dict[str, str] = {}
    for before, after in zip(removed, added, strict=True):
        old_tokens, new_tokens = _TOKEN.findall(before), _TOKEN.findall(after)
        if len(old_tokens) != len(new_tokens):
            return False
        for x, y in zip(old_tokens, new_tokens, strict=True):
            if x == y:
                continue
            if not (_IDENT.fullmatch(x) and _IDENT.fullmatch(y)) or {x, y} & _KEYWORDS:
                return False
            if forward.setdefault(x, y) != y or backward.setdefault(y, x) != x:
                return False
    return bool(forward) and all(
        x not in new_names and y not in old_names for x, y in forward.items()
    )


def _show(repo: Path, rev: str, path: str) -> str:
    try:
        return git(repo, "show", f"{rev}:{path}")
    except subprocess.CalledProcessError:
        return ""


def changed_lines(repo: Path, parent: str, fix: str, suffixes: tuple[str, ...],
                  max_files: int = 10) -> list[Line]:  # fmt: skip
    """The code lines ``fix`` deleted or changed, at ``parent``, minus what SZZ shouldn't blame:
    whitespace, comments, blank lines, test files, deleted files, moved lines and rename-only
    hunks. Empty when the fix changes more than ``max_files`` code files."""
    diff = git(repo, "diff", "-U0", "-w", "-M", "--no-color", "--no-ext-diff", parent, fix)
    parsed = _parse_diff(diff)
    files = [f for f in parsed if f.old and f.new and f.old.endswith(suffixes)
             and not is_test_path(f.old) and not is_test_path(f.new)]  # fmt: skip
    if len(files) > max_files:
        return []
    added_anywhere = {_norm(t) for f in parsed for h in f.hunks for t in h.added}
    lines: list[Line] = []
    for f in files:
        old, new = f.old or "", f.new or ""
        names: tuple[set[str], set[str]] | None = None
        for hunk in f.hunks:
            if not hunk.removed:
                continue
            if len(hunk.removed) == len(hunk.added):
                if names is None:
                    names = (_identifiers(_show(repo, parent, old)),
                             _identifiers(_show(repo, fix, new)))  # fmt: skip
                if rename_only(hunk.removed, hunk.added, *names):
                    continue
            for offset, text in enumerate(hunk.removed):
                if not text.strip() or is_comment(old, text) or _norm(text) in added_anywhere:
                    continue
                lines.append(Line(old, hunk.start + offset, text))
    return sorted(lines)


def blame(repo: Path, rev: str, path: str, numbers: list[int]) -> dict[int, Origin]:
    """Where each line of ``path`` at ``rev`` came from: whitespace ignored, moves and copies
    followed (within the file, and from files changed in the same commit), first parents
    only, so merged branches are blamed on their merge commit.

    The whole file is blamed, not just ``numbers``: git detects a moved block only when it
    sees the whole block, and a short changed line alone is below its move threshold."""
    if not numbers:
        return {}
    wanted = set(numbers)
    try:
        out = git(repo, "blame", "--line-porcelain", "-w", "-M", "-C", "--first-parent", rev,
                  "--", path)  # fmt: skip
    except subprocess.CalledProcessError:
        return {}
    origins: dict[int, Origin] = {}
    sha, orig, final, origin_path = "", 0, 0, path
    for row in out.splitlines():
        if row.startswith("\t"):
            if final in wanted:
                origins[final] = Origin(sha, origin_path, orig)
        elif re.match(r"^[0-9a-f]{40} \d+ \d+", row):
            fields = row.split()
            sha, orig, final = fields[0], int(fields[1]), int(fields[2])
        elif row.startswith("filename "):
            origin_path = row[len("filename ") :]
    return origins


def trace(repo: Path, parent: str, fix: str, suffixes: tuple[str, ...],
          max_files: int = 10) -> list[tuple[Line, Origin]]:  # fmt: skip
    """Every line ``fix`` changed that SZZ blames, with where it came from, sorted."""
    by_path: dict[str, list[Line]] = {}
    for line in changed_lines(repo, parent, fix, suffixes, max_files):
        by_path.setdefault(line.path, []).append(line)
    found: list[tuple[Line, Origin]] = []
    for path in sorted(by_path):
        origins = blame(repo, parent, path, [line.line for line in by_path[path]])
        found += [(line, origins[line.line]) for line in by_path[path] if line.line in origins]
    return sorted(found)


def digest(links: Iterable[Link]) -> str:
    """sha256 of the links as sorted JSON lines: equal for equal ledgers, run after run."""
    rows = sorted(json.dumps(link.model_dump(mode="json"), sort_keys=True) for link in links)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


AUDIT_COLUMNS = (
    "label", "target_pr", "target", "target_title", "fix_pr", "fix", "fix_title", "reason",
    "fix_date", "lag_days", "lines", "evidence", "verdict", "notes",
)  # fmt: skip


def _date(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%d")


def audit_rows(links: Iterable[Link], sample: int = 50, seed: int = 0,
               evidence_lines: int = 3) -> list[dict[str, str]]:  # fmt: skip
    """A seeded sample of SZZ labels (one row per introducing PR and fix) for a person to
    judge: each row has the fix, its date and lag, and up to ``evidence_lines`` blamed lines.
    The sample is chosen by hashing each label with the seed, so it doesn't depend on the
    order of ``links`` and a larger sample contains the smaller one."""
    pairs: dict[tuple[str, str], list[Link]] = {}
    for link in links:
        pairs.setdefault((link.target, link.fix), []).append(link)

    def rank(key: tuple[str, str]) -> str:
        return hashlib.sha256(f"{seed}:{key[0]}:{key[1]}".encode()).hexdigest()

    rows: list[dict[str, str]] = []
    for key in sorted(pairs, key=rank)[: max(sample, 0)]:
        group = sorted(pairs[key], key=lambda link: (link.path, link.line))
        first = group[0]
        evidence = " | ".join(f"{link.path}:{link.line} {link.text.strip()[:120]}"
                              for link in group[:evidence_lines])  # fmt: skip
        rows.append({
            "label": hashlib.sha256(f"{first.target}:{first.fix}".encode()).hexdigest()[:12],
            "target_pr": first.target_pr, "target": first.target,
            "target_title": first.target_title, "fix_pr": first.fix_pr, "fix": first.fix,
            "fix_title": first.fix_title, "reason": first.reason,
            "fix_date": _date(first.fix_time), "lag_days": f"{first.lag_days:g}",
            "lines": str(len(group)), "evidence": evidence, "verdict": "", "notes": "",
        })  # fmt: skip
    return sorted(rows, key=lambda row: (row["fix_date"], row["fix"], row["target"]))


def write_audit(rows: list[dict[str, str]]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=AUDIT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


class Agreement(BaseModel):
    judged: int
    agree: int
    disagree: int
    unsure: int
    blank: int
    rate: float | None  # agree / (agree + disagree)
    low: float | None  # Wilson 95% interval
    high: float | None


def agreement(sheet: str) -> Agreement:
    """Score a filled audit sheet: ``verdict`` is yes (the PR did introduce the bug the fix
    fixed), no, or unsure; anything else counts as blank."""
    counts = {"yes": 0, "no": 0, "unsure": 0, "blank": 0}
    for row in csv.DictReader(io.StringIO(sheet)):
        verdict = (row.get("verdict") or "").strip().lower()
        verdict = {"y": "yes", "n": "no", "agree": "yes", "disagree": "no"}.get(verdict, verdict)
        counts[verdict if verdict in counts else "blank"] += 1
    yes, no = counts["yes"], counts["no"]
    n = yes + no
    if n == 0:
        return Agreement(judged=0, agree=0, disagree=0, unsure=counts["unsure"],
                         blank=counts["blank"], rate=None, low=None, high=None)  # fmt: skip
    p, z = yes / n, 1.96
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return Agreement(judged=n, agree=yes, disagree=no, unsure=counts["unsure"],
                     blank=counts["blank"], rate=round(p, 4), low=round(max(0.0, centre - half), 4),
                     high=round(min(1.0, centre + half), 4))  # fmt: skip
