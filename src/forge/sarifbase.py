"""Which SARIF findings a PR introduces: the head's scan compared with the base's.

Security (``spec/scoring/security.v1.md``) counts a finding when it sits on a line the PR
added or modified. That rule needs one report, but it can be wrong both ways:

* a finding the PR causes on a line it didn't touch (a new data flow into an old sink, a
  dependency bump flagged on an unchanged manifest line) is called pre-existing;
* a finding that was already there but sits on a line the PR moved or edited is counted.

A scan of the merge base by the same trusted job settles both. This module matches the
head's results with the base's (by the scanner's own fingerprints, then by location through
the diff, then by message), lists where that baseline and Security's line rule disagree,
and checks which commit each report says it scanned. It reads files and runs read-only git
commands; it never runs a scanner and never changes a score, a gate or the fingerprint.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from forge import gitutil, sarif
from forge import spec as spec_mod
from forge.dimensions.security import Security

Side = Literal["base", "head"]
Revision = Literal["match", "mismatch", "not-stated"]
Match = Literal["fingerprint", "location", "message"]

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_PRINT_FIELDS = (("partial", "partialFingerprints"), ("full", "fingerprints"))
MIN_ABBREV = 7  # shortest abbreviated commit a report may state and still match


class ReportError(ValueError):
    """A named report is missing or isn't SARIF Forge can read."""


@dataclass(frozen=True)
class Result:
    finding: sarif.Finding
    fingerprints: tuple[tuple[str, str], ...]  # fingerprints and partialFingerprints
    report: str


class ReportInfo(BaseModel):
    name: str
    side: Side
    sha256: str
    tools: dict[str, str]  # tool name -> version(s), as the report states them
    revisions: list[str]  # versionControlProvenance revisionId of each run that states one
    expected: str  # the commit this side of the comparison is
    revision: Revision
    results: int


class Entry(BaseModel):
    tool: str
    rule: str
    severity: str  # as Security would rate it
    path: str
    line: int
    message: str
    on_added_line: bool  # Security's rule: on a line the PR added or modified
    match: Match | None = None  # how it was found on the base; None: new


class Baseline(BaseModel):
    base: str
    head: str
    reports: list[ReportInfo]
    new_elsewhere: list[Entry] = Field(default_factory=list)  # new; Security doesn't count it
    new_on_added: list[Entry] = Field(default_factory=list)  # new; Security counts it too
    existing_on_added: list[Entry] = Field(default_factory=list)  # Security counts; was on base
    existing_elsewhere: int = 0  # on base and off added lines: both agree it's old
    fixed: list[Entry] = Field(default_factory=list)  # on base, gone at head
    warnings: list[str] = Field(default_factory=list)

    @property
    def disagreements(self) -> int:
        return len(self.new_elsewhere) + len(self.existing_on_added)


# ---------------------------------------------------------------- reading reports


def _revision(stated: list[str], expected: str) -> Revision:
    if not stated:
        return "not-stated"
    ok = all(
        s == expected or (len(s) >= MIN_ABBREV and expected.startswith(s.lower())) for s in stated
    )
    return "match" if ok else "mismatch"


def load(path: Path, side: Side, expected: str) -> tuple[list[Result], ReportInfo]:
    """Every result with a file location, and what the report says about itself."""
    if not path.is_file():
        raise ReportError(f"SARIF report {path.name} is missing")
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
        results: list[Result] = []
        tools: dict[str, set[str]] = defaultdict(set)
        revisions: list[str] = []
        for run in data.get("runs") or []:
            driver = (run.get("tool") or {}).get("driver") or {}
            tool = str(driver.get("name", "unknown"))
            version = driver.get("semanticVersion") or driver.get("version") or ""
            tools[tool].add(str(version))
            for vcp in run.get("versionControlProvenance") or []:
                rev = str((vcp or {}).get("revisionId") or "").strip()
                if rev:
                    revisions.append(rev)
            rules = sarif._rules(run)
            for res in run.get("results") or []:
                finding = sarif._finding(tool, res, rules)
                if finding is None:
                    continue
                pairs = tuple(sorted(
                    (f"{kind}:{k}", str(v))
                    for kind, field in _PRINT_FIELDS
                    for k, v in (res.get(field) or {}).items()
                ))  # fmt: skip
                results.append(Result(finding, pairs, path.name))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ReportError(f"SARIF report {path.name} can't be read: {exc}") from exc
    info = ReportInfo(
        name=path.name, side=side, sha256=hashlib.sha256(raw).hexdigest(),
        tools={t: ", ".join(sorted(v - {""})) for t, v in sorted(tools.items())},
        revisions=sorted(set(revisions)), expected=expected,
        revision=_revision(sorted(set(revisions)), expected), results=len(results),
    )  # fmt: skip
    return results, info


# ---------------------------------------------------------------- the diff


def _hunks(diff: str) -> dict[str, list[tuple[int, int, int, int]]]:
    """Hunks per head path from ``git diff -U0`` output (deleted files are left out)."""
    hunks: dict[str, list[tuple[int, int, int, int]]] = {}
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:]
            current = None if target == "/dev/null" else target.removeprefix("b/")
            if current is not None:
                hunks.setdefault(current, [])
            continue
        match = _HUNK.match(line)
        if match and current is not None:
            hunks[current].append((int(match[1]), int(match[2] or "1"),
                                   int(match[3]), int(match[4] or "1")))  # fmt: skip
    return hunks


class LineMap:
    """Where each base line sits at the head, and which head lines the PR added.

    ``added`` uses the same diff as Security (no rename detection, so a renamed file is
    all added); moving a base line to the head detects renames, so a finding in a renamed
    file can still be found on the base.
    """

    def __init__(self, repo: Path, base: str, head: str) -> None:
        self.changed = gitutil.changed_files(repo, base, head)
        self.deleted = set(gitutil.deleted_files(repo, base, head))
        plain = gitutil.run_git(repo, "-c", "core.quotePath=false", "diff", "--no-renames",
                                "--no-color", "--no-ext-diff", "-U0", base, head)  # fmt: skip
        self._added: dict[str, set[int]] = {
            path: {n for _, _, start, length in hs for n in range(start, start + length)}
            for path, hs in _hunks(plain).items()
        }  # fmt: skip
        status = gitutil.run_git(repo, "diff", "--name-status", "-M", "-z", base, head)
        fields = [f for f in status.split("\0") if f]
        self._renamed: dict[str, str] = {}
        i = 0
        while i < len(fields):  # "R100 old new" for a rename or copy, "M path" otherwise
            code = fields[i]
            if code[:1] in ("R", "C") and i + 2 < len(fields):
                if code[:1] == "R":
                    self._renamed[fields[i + 1]] = fields[i + 2]
                i += 3
            else:
                i += 2
        moved = gitutil.run_git(repo, "-c", "core.quotePath=false", "diff", "-M", "--no-color",
                                "--no-ext-diff", "-U0", base, head)  # fmt: skip
        self._moved = _hunks(moved)

    def added(self, head_path: str) -> set[int]:
        return self._added.get(head_path, set())

    def head_path(self, base_path: str) -> str | None:
        if base_path in self._renamed:
            return self._renamed[base_path]
        return None if base_path in self.deleted else base_path

    def head_line(self, base_path: str, line: int) -> int | None:
        """The head line a base line became, or None if the PR removed or edited it."""
        head_path = self.head_path(base_path)
        if head_path is None:
            return None
        shift = 0
        for old_start, old_len, _, new_len in self._moved.get(head_path, []):
            first = old_start + 1 if old_len == 0 else old_start  # first old line affected
            after = old_start + 1 if old_len == 0 else old_start + old_len
            if line < first:
                break
            if line < after:
                return None
            shift += new_len - old_len
        return line + shift


# ---------------------------------------------------------------- matching


def _key(r: Result) -> tuple[str, str]:
    return (r.finding.tool, r.finding.rule)


def _same_prints(a: Result, b: Result) -> bool:
    """True when the two share fingerprint keys and agree on every one of them."""
    pa, pb = dict(a.fingerprints), dict(b.fingerprints)
    common = set(pa) & set(pb)
    return bool(common) and all(pa[k] == pb[k] for k in common)


def normalizer(files: list[str]) -> Callable[[str], str]:
    """A finding's path as a repository path: exact, or the longest file an absolute path
    ends with (as ``sarif.match_path`` does); otherwise unchanged."""
    known = set(files)

    def norm(path: str) -> str:
        if path in known:
            return path
        hits = [f for f in files if path.endswith("/" + f)]
        return max(hits, key=len) if hits else path

    return norm


def _order(r: Result) -> tuple[str, str, str, int, str, str]:
    f = r.finding
    return (f.tool, f.rule, f.path, f.start, f.message, r.report)


def match(
    base: list[Result],
    head: list[Result],
    lines: LineMap,
    base_norm: Callable[[str], str],
    head_norm: Callable[[str], str],
) -> tuple[list[tuple[Result, str, Match | None]], list[tuple[Result, str]]]:
    """Each head result with its repository path and how it was found on the base (None:
    new), plus the base results not found at the head. Three passes, strongest first:
    the scanner's fingerprints, the base line moved through the diff, then the message.
    Deterministic: both sides are sorted and each base result matches at most once.
    Every pass needs the same tool, rule and file (after renames)."""
    heads = sorted(head, key=_order)
    bases = sorted(base, key=_order)
    head_paths = [head_norm(h.finding.path) for h in heads]
    base_paths = [base_norm(b.finding.path) for b in bases]
    base_at_head = [lines.head_path(p) for p in base_paths]
    by_key: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, b in enumerate(bases):
        by_key[_key(b)].append(i)
    used: set[int] = set()
    found: list[Match | None] = [None] * len(heads)

    def same(kind: Match, h: Result, bi: int) -> bool:
        b = bases[bi]
        if kind == "fingerprint":
            return _same_prints(h, b)
        if kind == "location":
            return lines.head_line(base_paths[bi], b.finding.start) == h.finding.start
        return b.finding.message == h.finding.message

    passes: tuple[Match, ...] = ("fingerprint", "location", "message")
    for kind in passes:
        for hi, h in enumerate(heads):
            if found[hi] is not None:
                continue
            for bi in by_key[_key(h)]:
                if bi not in used and base_at_head[bi] == head_paths[hi] and same(kind, h, bi):
                    used.add(bi)
                    found[hi] = kind
                    break
    pairs = [(h, head_paths[i], found[i]) for i, h in enumerate(heads)]
    gone = [(b, base_paths[i]) for i, b in enumerate(bases) if i not in used]
    return pairs, gone


# ---------------------------------------------------------------- the comparison


def _tool_names(infos: list[ReportInfo], side: Side) -> set[str]:
    return {t for i in infos if i.side == side for t in i.tools}


def _entry(r: Result, path: str, severity: str, on_added: bool, how: Match | None) -> Entry:
    f = r.finding
    return Entry(tool=f.tool, rule=f.rule, severity=severity, path=path, line=f.start,
                 message=f.message, on_added_line=on_added, match=how)  # fmt: skip


def compare(
    repo: Path, base: str, head: str, base_reports: list[Path], head_reports: list[Path]
) -> Baseline:
    """Compare the head's SARIF with the base's for the PR ``base..head``.

    ``base`` is the commit the PR is diffed against (the merge base, as Security uses), and
    the base reports should be a scan of exactly that commit."""
    base_sha = gitutil.resolve(repo, base)
    head_sha = gitutil.resolve(repo, head)
    base_results: list[Result] = []
    head_results: list[Result] = []
    infos: list[ReportInfo] = []
    for p in sorted(base_reports):
        results, info = load(p, "base", base_sha)
        base_results += results
        infos.append(info)
    for p in sorted(head_reports):
        results, info = load(p, "head", head_sha)
        head_results += results
        infos.append(info)
    lines = LineMap(repo, base_sha, head_sha)
    changed = set(lines.changed)
    base_norm = normalizer(_files(repo, base_sha))
    head_norm = normalizer(_files(repo, head_sha))
    spec = spec_mod.load(Security.spec_file, Security.spec_sha256)
    out = Baseline(base=base_sha, head=head_sha, reports=infos, warnings=_warnings(infos))
    only_head = _tool_names(infos, "head") - _tool_names(infos, "base")
    only_base = _tool_names(infos, "base") - _tool_names(infos, "head")
    pairs, gone = match(base_results, head_results, lines, base_norm, head_norm)
    for r, path, how in pairs:
        f = r.finding
        if how is None and f.tool in only_head:
            continue  # the base never ran this tool; the warning says so
        on_added = path in changed and bool(lines.added(path) & set(range(f.start, f.end + 1)))
        entry = _entry(r, path, Security._severity(spec, f), on_added, how)
        if how is None:
            (out.new_on_added if on_added else out.new_elsewhere).append(entry)
        elif on_added:
            out.existing_on_added.append(entry)
        else:
            out.existing_elsewhere += 1
    for r, path in gone:
        if r.finding.tool not in only_base:
            out.fixed.append(_entry(r, path, Security._severity(spec, r.finding), False, None))
    return out


def _files(repo: Path, rev: str) -> list[str]:
    out = gitutil.run_git(repo, "ls-tree", "-r", "-z", "--name-only", rev)
    return sorted(f for f in out.split("\0") if f)


def _warnings(infos: list[ReportInfo]) -> list[str]:
    notes: list[str] = []
    for i in infos:
        if i.revision == "mismatch":
            stated = ", ".join(r[:12] for r in i.revisions)
            notes.append(f"{i.side} report {i.name} says it scanned {stated}, "
                         f"not {i.expected[:12]}")  # fmt: skip
        elif i.revision == "not-stated":
            notes.append(f"{i.side} report {i.name} doesn't say which commit it scanned "
                         "(no versionControlProvenance revisionId)")  # fmt: skip
    base_names, head_names = _tool_names(infos, "base"), _tool_names(infos, "head")
    for name in sorted(head_names - base_names):
        notes.append(f"the base scan didn't run {name}; its head findings aren't compared")
    for name in sorted(base_names - head_names):
        notes.append(f"the head scan didn't run {name}; its base findings aren't compared")
    for name in sorted(base_names & head_names):
        b = sorted({i.tools[name] for i in infos if i.side == "base" and name in i.tools})
        h = sorted({i.tools[name] for i in infos if i.side == "head" and name in i.tools})
        if b != h:
            notes.append(f"{name} versions differ (base {'; '.join(b) or 'not stated'}, head "
                         f"{'; '.join(h) or 'not stated'}): some differences may come from "
                         "the scanner, not the PR")  # fmt: skip
    return notes


# ---------------------------------------------------------------- output


def _rows(entries: list[Entry], limit: int = 25) -> list[str]:
    rows = ["| Severity | Finding | Where |", "|---|---|---|"]
    order = {s: i for i, s in enumerate(("critical", "high", "medium", "low"))}
    ranked = sorted(entries, key=lambda e: (order.get(e.severity, 9), e.path, e.line, e.rule))
    for e in ranked[:limit]:
        text = f"{e.tool} {e.rule}: {e.message}".replace("|", "\\|")
        rows.append(f"| {e.severity} | {text} | `{e.path}:{e.line}` |")
    if len(ranked) > limit:
        rows.append(f"| | … and {len(ranked) - limit} more | |")
    return rows


def markdown(b: Baseline) -> str:
    """The comparison for a person: where the baseline and Security's line rule disagree."""
    lines = [
        "### Security baseline (shown only, not scored)",
        "",
        f"Head `{b.head[:12]}` compared with a scan of base `{b.base[:12]}`. Security's score "
        "and gate still use its locked rule (findings on lines the PR added).",
        "",
        "| | Count |",
        "|---|---|",
        f"| New, on lines the PR added (both agree) | {len(b.new_on_added)} |",
        f"| **New, on lines the PR didn't touch** (Security doesn't count them) "
        f"| {len(b.new_elsewhere)} |",
        f"| **Already on the base, on lines the PR added** (Security counts them) "
        f"| {len(b.existing_on_added)} |",
        f"| Already on the base, elsewhere (both agree) | {b.existing_elsewhere} |",
        f"| Fixed: on the base, gone at the head | {len(b.fixed)} |",
        "",
    ]
    if b.warnings:
        lines += ["**Check the evidence:**", ""] + [f"- {w}" for w in b.warnings] + [""]
    for title, entries in (
        ("New findings on lines the PR didn't touch", b.new_elsewhere),
        ("Findings Security counts that were already on the base", b.existing_on_added),
    ):
        if entries:
            lines += [f"#### {title}", "", *_rows(entries), ""]
    lines += ["| Report | Side | Revision | Tools | SHA-256 |", "|---|---|---|---|---|"]
    for i in b.reports:
        tools = ", ".join(f"{t} {v}".strip() for t, v in i.tools.items()) or "none"
        lines.append(f"| {i.name} | {i.side} | {i.revision} | {tools} | `{i.sha256[:12]}` |")
    return "\n".join(lines) + "\n"
