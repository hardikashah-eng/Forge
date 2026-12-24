"""Who wrote the lines a PR adds: people, agents, or both.

Forge reads attribution that other tools record and never guesses it:

- **Agent Trace** records (https://agent-trace.dev, v0.1 RFC): JSON files, or JSON in a
  git notes ref (default ``refs/notes/agent-trace``);
- **Git AI** authorship logs (v3 text format) in ``refs/notes/ai``.

Line numbers in a record refer to the revision it was recorded at, so every line the PR
adds is traced back with ``git blame`` to the commit and original line that introduced it,
and looked up there. Lines with no record are *unknown*, never assumed human.

Provenance is shown on the scorecard but is not scored and not in the fingerprint: notes
travel separately from commits, so the same revisions can arrive with or without them.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from forge import gitdiff

Kind = str  # "ai", "human", "mixed" or "unknown", as in Agent Trace
DEFAULT_NOTES = ("refs/notes/ai", "refs/notes/agent-trace")


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: Kind
    agent: str | None


@dataclass
class Sources:
    """Attributed line spans, keyed by (commit, path at that commit)."""

    spans: dict[tuple[str, str], list[Span]] = field(default_factory=dict)
    unscoped: dict[str, list[Span]] = field(default_factory=dict)  # records with no revision
    problems: list[str] = field(default_factory=list)

    def add(self, revision: str | None, path: str, span: Span) -> None:
        if revision:
            self.spans.setdefault((revision, path), []).append(span)
        else:
            self.unscoped.setdefault(path, []).append(span)

    def lookup(self, commit: str, path: str, line: int) -> Span | None:
        """The span covering ``line`` of ``path`` as recorded at ``commit`` (a full SHA, or
        a record's abbreviated revision)."""
        candidates = list(self.spans.get((commit, path), []))
        candidates += [s for (rev, p), spans in self.spans.items()
                       if p == path and len(rev) < 40 and commit.startswith(rev)
                       for s in spans]  # fmt: skip
        return next((s for s in candidates if s.start <= line <= s.end), None)


@dataclass
class Summary:
    lines: int = 0
    by_kind: Counter[str] = field(default_factory=Counter)
    by_agent: Counter[str] = field(default_factory=Counter)
    files: dict[str, Counter[str]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    @property
    def attributed(self) -> int:
        return self.lines - self.by_kind.get("unknown", 0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "lines": self.lines,
            "attributed": self.attributed,
            "by_kind": dict(sorted(self.by_kind.items())),
            "by_agent": dict(sorted(self.by_agent.items())),
            "files": {p: dict(sorted(c.items())) for p, c in sorted(self.files.items())},
            "problems": self.problems,
        }


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


class _Malformed(ValueError):
    """A field of an Agent Trace record has the wrong type for the spec."""


def _obj(value: Any, where: str) -> dict[str, Any]:
    if not value:
        return {}
    if not isinstance(value, dict):
        raise _Malformed(f"{where} isn't an object")
    return value


def _objs(value: Any, where: str) -> list[dict[str, Any]]:
    if not value:
        return []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise _Malformed(f"{where} isn't a list of objects")
    return value


def _line(r: dict[str, Any], key: str) -> int:
    try:
        return int(r.get(key, 0))
    except (TypeError, ValueError, OverflowError):
        raise _Malformed(f"{key} isn't a line number") from None


def _contributor(obj: Any, tool: str | None) -> tuple[Kind, str | None]:
    obj = _obj(obj, "contributor")
    kind = str(obj.get("type") or "unknown")
    if kind not in ("ai", "human", "mixed", "unknown"):
        kind = "unknown"
    model = obj.get("model_id")
    agent = " / ".join(str(x) for x in (tool, model) if x) or None
    return kind, agent if kind in ("ai", "mixed") else None


def _trace_ranges(record: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any], Any]]:
    """(path, range, the conversation's contributor) for every range in a record."""
    for f in _objs(record.get("files"), "files"):
        path = str(f.get("path") or "").removeprefix("./")
        if path:
            yield from _file_ranges(path, _objs(f.get("conversations"), "conversations"))


def _file_ranges(
    path: str, conversations: list[dict[str, Any]]
) -> Iterator[tuple[str, dict[str, Any], Any]]:
    for conv in conversations:
        for r in _objs(conv.get("ranges"), "ranges"):
            yield path, r, conv.get("contributor")


def _trace_spans(
    record: dict[str, Any], revision: str | None
) -> Iterator[tuple[str | None, str, Span]]:
    rev = revision or _obj(record.get("vcs"), "vcs").get("revision")
    tool = _obj(record.get("tool"), "tool").get("name")
    for path, r, contributor in _trace_ranges(record):
        kind, agent = _contributor(r.get("contributor") or contributor, tool)
        start, end = _line(r, "start_line"), _line(r, "end_line")
        if 1 <= start <= end:
            yield str(rev) if rev else None, path, Span(start, end, kind, agent)


def add_agent_trace(
    sources: Sources, record: dict[str, Any], revision: str | None = None, origin: str = "record"
) -> None:
    """Add one Agent Trace record. ``revision`` overrides ``vcs.revision`` (git notes).

    A record with a field of the wrong type is skipped whole and named in ``problems``
    (``origin`` says where it came from), so its lines stay *unknown* rather than half
    attributed, and one bad record never stops the scorecard."""
    try:
        spans = list(_trace_spans(record, revision))
    except _Malformed as exc:
        sources.problems.append(f"{origin}: skipped an Agent Trace record ({exc})")
        return
    for rev, path, span in spans:
        sources.add(rev, path, span)


_RANGE = re.compile(r"^(\d+)(?:-(\d+))?$")


def _git_ai_agents(meta_text: str) -> dict[str, str]:
    """Prompt hash -> "tool / model", from a Git AI log's JSON metadata."""
    try:
        prompts = json.loads(meta_text.strip() or "{}").get("prompts") or {}
    except (ValueError, AttributeError):
        return {}
    agents: dict[str, str] = {}
    for prompt, record in prompts.items() if isinstance(prompts, dict) else ():
        agent_id = record.get("agent_id") if isinstance(record, dict) else None
        if isinstance(agent_id, dict):  # else the spans are labelled plain "git-ai"
            agents[prompt] = " / ".join(
                str(agent_id[k]) for k in ("tool", "model") if agent_id.get(k)
            )
    return agents


def _spans(ranges: str, agent: str) -> list[Span]:
    matches = (_RANGE.match(piece) for piece in ranges.split(","))
    return [Span(int(m.group(1)), int(m.group(2) or m.group(1)), "ai", agent)
            for m in matches if m]  # fmt: skip


def add_git_ai(sources: Sources, note: str, commit: str) -> None:
    """Add a Git AI authorship log (v3): attested file paths, each followed by indented
    ``<prompt hash> <ranges>`` lines, then ``---`` and JSON metadata naming the agents."""
    text, _, meta_text = note.partition("\n---")
    agents = _git_ai_agents(meta_text)
    path = ""
    for raw in text.splitlines():
        parts = raw.split()
        if parts and not raw.startswith((" ", "\t")):
            path = raw.strip().strip('"')
        elif len(parts) == 2 and path:
            for span in _spans(parts[1], agents.get(parts[0]) or "git-ai"):
                sources.add(commit, path, span)


def _records(data: Any) -> list[dict[str, Any]]:
    return [r for r in (data if isinstance(data, list) else [data]) if isinstance(r, dict)]


def add_note(sources: Sources, text: str, commit: str) -> None:
    """A note in either format: JSON (Agent Trace) or Git AI's text log."""
    stripped = text.strip()
    if not stripped.startswith(("{", "[")):
        add_git_ai(sources, text, commit)
        return
    try:
        data = json.loads(stripped)
    except ValueError:
        sources.problems.append(f"note on {commit[:12]} isn't valid JSON")
        return
    for record in _records(data):
        add_agent_trace(sources, record, revision=commit, origin=f"note on {commit[:12]}")


def load_notes(repo: Path, commits: Iterable[str], refs: Iterable[str] = DEFAULT_NOTES,
               sources: Sources | None = None) -> Sources:  # fmt: skip
    sources = sources or Sources()
    wanted = set(commits)
    for ref in refs:
        try:
            listing = _git(repo, "notes", "--ref", ref, "list")
        except subprocess.CalledProcessError:
            continue  # no such notes ref
        for line in listing.splitlines():
            blob, _, commit = line.partition(" ")
            if commit in wanted:
                add_note(sources, _git(repo, "cat-file", "-p", blob), commit)
    return sources


def load_files(paths: Iterable[Path], sources: Sources | None = None) -> Sources:
    """Agent Trace records from JSON files, or from every ``*.json`` in a directory."""
    sources = sources or Sources()
    files = [f for p in paths for f in (sorted(p.rglob("*.json")) if p.is_dir() else [p])]
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            sources.problems.append(f"{f.name}: {exc}")
            continue
        for record in _records(data):
            add_agent_trace(sources, record, origin=f.name)
    return sources


def _added_lines(repo: Path, base: str, head: str) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    diff = gitdiff.patch(repo, "--no-renames", "-U0", base, head)
    path = ""
    header = False  # between a file's "diff --git" line and its first hunk
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path, header = "", True
        elif header and line.startswith("+++ "):
            name = _git_path(line[4:].removesuffix("\t"))  # git adds a tab after a space
            path = name[2:] if name.startswith("b/") else ""
        elif line.startswith("@@"):  # a hunk; an added line here starts with "+", never "@@"
            header = False
            if path:
                new = line.split()[2].lstrip("+")
                start, _, count = new.partition(",")
                n = int(count) if count else 1
                out.setdefault(path, []).extend(range(int(start), int(start) + n))
    return out


_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def _git_path(text: str) -> str:
    """A file name as git prints it in a diff or blame: as is, or C-quoted when it has
    special or (with ``core.quotePath``) non-ASCII characters, as in ``"caf\\303\\251.py"``."""
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return text
    raw = bytearray()
    body, i = text[1:-1], 0
    while i < len(body):
        ch = body[i]
        if ch != "\\" or i + 1 == len(body):
            raw += ch.encode("utf-8", "surrogateescape")
            i += 1
        elif body[i + 1] in _C_ESCAPES:
            raw.append(_C_ESCAPES[body[i + 1]])
            i += 2
        else:  # three octal digits: one byte of the UTF-8 name
            raw.append(int(body[i + 1 : i + 4], 8) & 0xFF)
            i += 4
    return raw.decode("utf-8", "surrogateescape")


def _blame(repo: Path, head: str, path: str, lines: list[int]) -> dict[int, tuple[str, str, int]]:
    """head line -> (commit, path at that commit, line at that commit)."""
    out: dict[int, tuple[str, str, int]] = {}
    for start, end in _runs(lines):
        porcelain = _git(repo, "blame", "--porcelain", "-L", f"{start},{end}", head, "--", path)
        out.update(_parse_blame(porcelain, path))
    return out


_BLAME_HEADER = re.compile(r"^([0-9a-f]{40}) (\d+) (\d+)")


def _parse_blame(porcelain: str, path: str) -> dict[int, tuple[str, str, int]]:
    out: dict[int, tuple[str, str, int]] = {}
    names: dict[str, str] = {}
    current: tuple[str, int, int] = ("", 0, 0)
    for row in porcelain.splitlines():
        header = _BLAME_HEADER.match(row)
        if header:
            current = (header.group(1), int(header.group(2)), int(header.group(3)))
        elif row.startswith("filename "):
            names[current[0]] = _git_path(row[len("filename ") :])
        elif row.startswith("\t"):
            out[current[2]] = (current[0], names.get(current[0], path), current[1])
    return out


def _runs(lines: list[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for n in sorted(set(lines)):
        if runs and n == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], n)
        else:
            runs.append((n, n))
    return runs


def _span_at(sources: Sources, path: str, line: int, origin: tuple[str, str, int]) -> Span | None:
    """The record covering a head line: where blame says it came from, else a record with
    no revision, which describes the file as it is now."""
    commit, old_path, old_line = origin
    found = sources.lookup(commit, old_path, old_line)
    if found is None:
        found = next((s for s in sources.unscoped.get(path, []) if s.start <= line <= s.end), None)
    return found


def attribute(repo: Path, base: str, head: str, sources: Sources) -> Summary:
    """Attribute every line the PR adds (base → head)."""
    summary = Summary(problems=list(sources.problems))
    for path, lines in sorted(_file_lines(repo, base, head).items()):
        spans = [_span_at(sources, path, line, origin)
                 for line, origin in sorted(_blame(repo, head, path, lines).items())]  # fmt: skip
        counts = Counter(span.kind if span else "unknown" for span in spans)
        summary.by_agent.update(span.agent for span in spans if span and span.agent)
        summary.files[path] = counts
        summary.by_kind.update(counts)
        summary.lines += sum(counts.values())
    return summary


def _file_lines(repo: Path, base: str, head: str) -> dict[str, list[int]]:
    """The lines the change adds, per file, without submodules.

    A submodule's diff is one ``+Subproject commit`` line, but nobody wrote it in this repo
    and ``git blame`` has no file to read at a gitlink (mode 160000), so it is left out.
    """
    listing = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "-r", "-z", head], capture_output=True, check=True
    ).stdout
    entries = (entry.partition(b"\t") for entry in listing.split(b"\0"))
    submodules = {path.decode("utf-8", "replace") for meta, _, path in entries
                  if meta.startswith(b"160000 ")}  # fmt: skip
    added = _added_lines(repo, base, head)
    return {path: lines for path, lines in added.items() if path not in submodules}


def commits(repo: Path, base: str, head: str) -> list[str]:
    return _git(repo, "rev-list", f"{base}..{head}").split()


def markdown(summary: Summary) -> str:
    """The scorecard section: who wrote the added lines. Not scored."""
    if not summary.lines:
        return ""
    from forge.mdtable import code  # here, not at the top: keeps clear of open import edits

    pct = {k: 100 * v / summary.lines for k, v in summary.by_kind.items()}
    parts = ", ".join(f"{k} {pct[k]:.0f}%" for k in ("ai", "mixed", "human", "unknown")
                      if k in pct)  # fmt: skip
    lines = ["", f"<details><summary>Provenance (not scored): {summary.lines} added lines, "
             f"{parts}</summary>", "", "| File | AI | Mixed | Human | Unknown |",
             "|---|---|---|---|---|"]  # fmt: skip
    for path, c in sorted(summary.files.items()):
        lines.append(f"| {code(path)} | {c.get('ai', 0)} | {c.get('mixed', 0)} "
                     f"| {c.get('human', 0)} | {c.get('unknown', 0)} |")  # fmt: skip
    if summary.by_agent:
        agents = ", ".join(f"{a} ({n} lines)" for a, n in summary.by_agent.most_common())
        lines += ["", f"Agents: {agents}"]
    lines += [f"- {p}" for p in summary.problems]
    lines += ["", "Read from Agent Trace records and Git AI notes; lines with no record are "
              "*unknown*.", "", "</details>", ""]  # fmt: skip
    return "\n".join(lines)
