"""Which commits in a PR an agent made, and what each agent commit did to Compliance.

The gate checks the PR's author against the agent registry. A PR opened by a person can
still carry commits an agent made: a coding agent asked to fix review comments, Copilot
pushing "fix" commits to someone's branch, an assistant named as co-author. ``classify``
reads, for every commit in ``base..head``, the evidence git already holds:

- the author and committer identity, matched against a table of known agent accounts
  (``KNOWN_AGENTS``) and a repo's own table (``load_identities``);
- ``Co-authored-by:`` trailers naming an agent, and the ``Forge-Agent:`` trailer an agent
  declares;
- Agent Trace records and Git AI notes recorded at that commit (see ``forge.provenance``).

Each commit is ``agent``, ``mixed`` (a person's commit with an agent co-author or agent-
written lines on record), ``bot`` (automation that isn't an AI agent) or ``unknown`` (no
agent evidence; never assumed human). Every kind lists the signals behind it.

``rescore`` then scores Compliance after each agent or mixed commit and after its parent,
both against the PR's base, so a reviewer sees which agent commit added which findings.
Security isn't re-scored: its SARIF evidence describes the head only, and its line numbers
mean nothing at an earlier commit.

All of this is shown, never scored or gated. Commit identities and trailers are claims
anyone can type until commits are signed (docs/provenance.md, "Signed agent provenance").
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from forge import gitutil, provenance

Kind = Literal["agent", "mixed", "bot", "unknown"]
KINDS: tuple[Kind, ...] = ("agent", "mixed", "bot", "unknown")
RESCORED = "compliance"  # the gating dimension whose evidence Forge computes per revision


@dataclass(frozen=True)
class Identity:
    """An agent's git identity. Patterns are matched case-insensitively; ``*`` is the only
    wildcard (``[bot]`` is literal)."""

    agent: str
    names: tuple[str, ...] = ()
    emails: tuple[str, ...] = ()

    def matches(self, name: str, email: str) -> bool:
        return any(_glob(p, name) for p in self.names) or any(_glob(p, email) for p in self.emails)


# Identities these agents commit or co-author under, as their vendors document or ship
# them. A starting set, not a complete one: add others in .forge/agent-identities.yaml.
KNOWN_AGENTS: tuple[Identity, ...] = (
    Identity("GitHub Copilot", names=("copilot", "copilot-swe-agent[bot]"),
             emails=("*+copilot@users.noreply.github.com",
                     "*+copilot-swe-agent[bot]@users.noreply.github.com")),
    Identity("Claude", names=("claude[bot]",),
             emails=("noreply@anthropic.com", "*+claude[bot]@users.noreply.github.com")),
    Identity("Devin", names=("devin-ai-integration[bot]",),
             emails=("*+devin-ai-integration[bot]@users.noreply.github.com",)),
    Identity("Cursor", emails=("cursoragent@cursor.com",)),
    Identity("Jules", names=("google-labs-jules[bot]",),
             emails=("*+google-labs-jules[bot]@users.noreply.github.com",)),
    Identity("Aider", names=("* (aider)",), emails=("noreply@aider.chat",)),
)  # fmt: skip

_NOREPLY = re.compile(r"^(?:\d+\+)?([^@]+)@users\.noreply\.github\.com$", re.IGNORECASE)
_PERSON = re.compile(r"^\s*(.*?)\s*<([^>]*)>\s*$")
CO_AUTHOR = "co-authored-by"
DECLARED = "forge-agent"


def _glob(pattern: str, value: str) -> bool:
    regex = ".*".join(re.escape(part) for part in pattern.lower().split("*"))
    return re.fullmatch(regex, value.lower()) is not None


def _bot(name: str, email: str) -> bool:
    return name.lower().endswith("[bot]") or "[bot]@" in email.lower()


def load_identities(path: Path) -> tuple[Identity, ...]:
    """A repo's own agent identities from a YAML file (see ``parse_identities``)."""
    return parse_identities(path.read_text(encoding="utf-8"), str(path))


def parse_identities(text: str, path: str) -> tuple[Identity, ...]:
    """``agents: [{agent, names: [...], emails: [...]}]``; ValueError if it isn't that."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: not YAML ({exc})") from exc
    rows = data.get("agents") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"{path}: expected a list under 'agents'")
    out: list[Identity] = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not str(row.get("agent") or "").strip():
            raise ValueError(f"{path}: agents[{i}] needs an 'agent' name")
        names = tuple(str(n) for n in row.get("names") or [])
        emails = tuple(str(e) for e in row.get("emails") or [])
        if not names and not emails:
            raise ValueError(f"{path}: agents[{i}] needs 'names' or 'emails'")
        out.append(Identity(str(row["agent"]).strip(), names, emails))
    return tuple(out)


class Signal(BaseModel):
    """One piece of evidence that an agent took part in a commit."""

    source: Literal["author", "committer", "co-author", "declared", "record"]
    agent: str
    detail: str


class RegistryNote(BaseModel):
    login: str
    agent: str | None
    allowed: bool
    message: str


class CommitAuthor(BaseModel):
    sha: str
    parents: list[str]
    subject: str
    author: str  # "Name <email>"
    committer: str
    kind: Kind
    agents: list[str]
    signals: list[Signal] = Field(default_factory=list)
    logins: list[str] = Field(default_factory=list)  # accounts the agent identity names
    registry: RegistryNote | None = None


class Rescore(BaseModel):
    """Compliance after one agent or mixed commit, against the PR's base."""

    commit: str
    agents: list[str]
    status: Literal["scored", "skipped"]
    reason: str = ""
    before_gate: str | None = None  # at the commit's first parent
    after_gate: str | None = None
    before_score: int | None = None
    after_score: int | None = None
    # The findings Compliance lists (defects, test bypass) at the commit and not at its parent
    new_findings: list[str] = Field(default_factory=list)
    incomplete: list[str] = Field(default_factory=list)  # evidence missing at the commit

    @property
    def worse(self) -> bool:
        order = {"pass": 0, "review": 1, "block": 2}
        return self.status == "scored" and order.get(self.after_gate or "pass", 0) > order.get(
            self.before_gate or "pass", 0
        )


class Report(BaseModel):
    base: str
    head: str
    commits: list[CommitAuthor]
    rescores: list[Rescore] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)

    def counts(self) -> dict[str, int]:
        c = Counter(commit.kind for commit in self.commits)
        return {k: c.get(k, 0) for k in KINDS}


# ── reading the commits ──────────────────────────────────────────────────────────────

_FIELDS = "%H%x00%P%x00%an%x00%ae%x00%cn%x00%ce%x00%s%x00%(trailers:only,unfold)%x1e"


@dataclass(frozen=True)
class _Raw:
    sha: str
    parents: tuple[str, ...]
    author: tuple[str, str]
    committer: tuple[str, str]
    subject: str
    trailers: tuple[tuple[str, str], ...]


def _log(repo: Path, base: str, head: str) -> list[_Raw]:
    out = gitutil.run_git(repo, "log", "--reverse", "--topo-order", f"--format={_FIELDS}",
                          f"{base}..{head}")  # fmt: skip
    commits: list[_Raw] = []
    for record in out.split("\x1e"):
        parts = record.strip("\n").split("\x00")
        if len(parts) != 8:
            continue
        sha, parents, an, ae, cn, ce, subject, trailer_text = parts
        trailers = tuple(
            (key.strip().lower(), value.strip())
            for key, sep, value in (line.partition(":") for line in trailer_text.splitlines())
            if sep and key.strip()
        )
        commits.append(_Raw(sha, tuple(parents.split()), (an, ae), (cn, ce), subject, trailers))
    return commits


def _person(value: str) -> tuple[str, str]:
    m = _PERSON.match(value)
    return (m.group(1), m.group(2)) if m else (value.strip(), "")


def _agent_of(name: str, email: str, identities: tuple[Identity, ...]) -> str | None:
    return next((i.agent for i in identities if i.matches(name, email)), None)


def _logins(name: str, email: str) -> list[str]:
    """Accounts an identity names: a ``[bot]`` user name, a GitHub noreply address's login."""
    out = [name] if name.lower().endswith("[bot]") else []
    m = _NOREPLY.match(email)
    if m and m.group(1) not in out:
        out.append(m.group(1))
    return out


def _signals(raw: _Raw, identities: tuple[Identity, ...],
             sources: provenance.Sources) -> list[Signal]:  # fmt: skip
    found: list[Signal] = []
    name, email = raw.author
    if agent := _agent_of(name, email, identities):
        found.append(Signal(source="author", agent=agent, detail=f"{name} <{email}>"))
    name, email = raw.committer
    if agent := _agent_of(name, email, identities):
        found.append(Signal(source="committer", agent=agent, detail=f"{name} <{email}>"))
    for key, value in raw.trailers:
        if key == CO_AUTHOR:
            name, email = _person(value)
            agent = _agent_of(name, email, identities)
            if agent:
                found.append(Signal(source="co-author", agent=agent, detail=value))
        elif key == DECLARED and value:
            found.append(Signal(source="declared", agent=value, detail=f"Forge-Agent: {value}"))
    recorded = sorted({(s.agent or "unnamed agent", path)
                       for (rev, path), spans in sources.spans.items() if rev == raw.sha
                       for s in spans if s.kind in ("ai", "mixed")})  # fmt: skip
    for agent, path in recorded:
        found.append(Signal(source="record", agent=agent, detail=f"lines in {path}"))
    return found


def _kind(raw: _Raw, signals: list[Signal]) -> Kind:
    if any(s.source in ("author", "declared") for s in signals):
        return "agent"
    if signals:
        return "mixed"
    if _bot(*raw.author):
        return "bot"
    return "unknown"


def classify(
    repo: Path,
    base: str,
    head: str = "HEAD",
    identities: tuple[Identity, ...] = (),
    sources: provenance.Sources | None = None,
    registry_root: Path | None = None,
) -> Report:
    """Who made each commit in ``base..head`` (``base`` is used as the merge base).

    ``identities`` come before ``KNOWN_AGENTS``; ``sources`` adds Agent Trace / Git AI
    records (notes in the repo are read either way). With ``registry_root``, each agent
    commit's account is looked up in the agent registry; that is shown, not enforced.
    """
    repo = repo.resolve()
    head_sha = gitutil.resolve(repo, head)
    base_sha = gitutil.merge_base(repo, gitutil.resolve(repo, base), head_sha)
    raws = _log(repo, base_sha, head_sha)
    sources = provenance.load_notes(repo, [r.sha for r in raws], sources=sources)
    table = tuple(identities) + KNOWN_AGENTS
    commits: list[CommitAuthor] = []
    for raw in raws:
        signals = _signals(raw, table, sources)
        kind = _kind(raw, signals)
        logins: list[str] = []
        for s in signals:
            if s.source in ("author", "committer", "co-author"):
                name, email = _person(s.detail)
                logins += [x for x in _logins(name, email) if x not in logins]
        commits.append(CommitAuthor(
            sha=raw.sha, parents=list(raw.parents), subject=raw.subject,
            author=f"{raw.author[0]} <{raw.author[1]}>",
            committer=f"{raw.committer[0]} <{raw.committer[1]}>", kind=kind,
            agents=sorted({s.agent for s in signals}), signals=signals, logins=logins,
        ))  # fmt: skip
    report = Report(base=base_sha, head=head_sha, commits=commits, problems=list(sources.problems))
    if registry_root is not None:
        _check_registry(report, registry_root)
    return report


def _check_registry(report: Report, root: Path) -> None:
    from forge import registry  # only when asked: the registry is a separate checkout

    for commit in report.commits:
        if commit.kind not in ("agent", "mixed"):
            continue
        if not commit.logins:
            report.problems.append(f"{commit.sha[:12]}: no account to look up in the registry "
                                   f"({', '.join(commit.agents)})")  # fmt: skip
            continue
        checks = [registry.check(root, login) for login in commit.logins]
        found = next((c for c in checks if c.agent is not None), checks[0])
        commit.registry = RegistryNote(login=found.login, agent=found.agent,
                                       allowed=found.allowed, message=found.message)  # fmt: skip


# ── re-scoring Compliance after each agent commit ────────────────────────────────────


def _finding(item: Any) -> str:
    return f"{item.path}: {item.message}"


def rescore(repo: Path, report: Report, target: str, max_scores: int = 20) -> Report:
    """Compliance after each agent or mixed commit and after its first parent, against the
    PR's base, with the policy read from ``target`` (the target branch, never the PR).

    Each revision is scored once and at most ``max_scores`` revisions are scored; commits
    past that are listed as skipped, never guessed.
    """
    from forge import scorecard  # scoring pulls in every dimension; only load it here

    repo = repo.resolve()
    in_range = {c.sha for c in report.commits}
    cache: dict[str, Any] = {}

    def at(sha: str) -> Any:
        if sha not in cache:
            card = scorecard.score(repo, report.base, sha, policy_ref=target,
                                   only=[RESCORED], use_merge_base=False)  # fmt: skip
            cache[sha] = card.dimension(RESCORED)
        return cache[sha]

    for commit in report.commits:
        if commit.kind not in ("agent", "mixed"):
            continue
        entry = Rescore(commit=commit.sha, agents=commit.agents, status="skipped")
        report.rescores.append(entry)
        parent = commit.parents[0] if commit.parents else ""
        if parent != report.base and parent not in in_range:
            entry.reason = "its first parent isn't in the PR"
            continue
        needed = [s for s in (commit.sha, parent) if s != report.base and s not in cache]
        if len(cache) + len(needed) > max_scores:
            entry.reason = f"over the limit of {max_scores} scored revisions"
            continue
        after = at(commit.sha)
        before = at(parent) if parent != report.base else None
        if after is None:
            entry.reason = f"{RESCORED} is disabled by policy"
            continue
        old = {_finding(i) for i in before.items} if before is not None else set()
        entry.status = "scored"
        entry.after_gate, entry.after_score = after.gate, after.score
        entry.before_gate = before.gate if before is not None else "pass"
        entry.before_score = before.score if before is not None else None
        entry.new_findings = sorted({_finding(i) for i in after.items} - old)
        entry.incomplete = list(after.incomplete)
    return report


# ── showing it ───────────────────────────────────────────────────────────────────────


def _how(commit: CommitAuthor) -> str:
    labels = {"author": "author", "committer": "committer", "co-author": "co-author trailer",
              "declared": "Forge-Agent trailer", "record": "line record"}  # fmt: skip
    seen = sorted({labels[s.source] for s in commit.signals})
    if seen:
        return ", ".join(seen)
    return "[bot] account" if commit.kind == "bot" else "no agent evidence"


def _state(gate: str | None, score: int | None) -> str:
    return (gate or "pass").upper() + (f" {score}" if score is not None else "")


def _gap(r: Rescore) -> str:
    return f" (evidence incomplete: {_cell(r.incomplete[0])})" if r.incomplete else ""


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def markdown(report: Report, max_rows: int = 30) -> str:
    """The scorecard section. Not scored."""
    if not report.commits:
        return ""
    counts = report.counts()
    summary = ", ".join(f"{n} {k}" for k, n in counts.items() if n)
    lines = ["", f"<details><summary>Agent commits (not scored): {len(report.commits)} "
             f"commits, {summary}</summary>", "", "| Commit | Kind | Agents | Evidence |",
             "|---|---|---|---|"]  # fmt: skip
    for c in report.commits[:max_rows]:
        agents = ", ".join(c.agents) or "–"
        if c.registry is not None:
            agents += " (onboarded)" if c.registry.allowed else " (not onboarded)"
        lines.append(f"| `{c.sha[:7]}` {_cell(c.subject[:60])} | {c.kind} | {_cell(agents)} "
                     f"| {_how(c)} |")  # fmt: skip
    if len(report.commits) > max_rows:
        lines.append(f"| … {len(report.commits) - max_rows} more | | | |")
    if report.rescores:
        lines += [
            "",
            "Compliance after each agent commit (against the PR's base):",
            "",
            "| Commit | Agents | Before → after | New findings |",
            "|---|---|---|---|",
        ]
        for r in report.rescores:
            if r.status != "scored":
                lines.append(f"| `{r.commit[:7]}` | {_cell(', '.join(r.agents))} | not re-scored: "
                             f"{r.reason} | |")  # fmt: skip
                continue
            mark = " ⚠️" if r.worse else ""
            found = "; ".join(_cell(f) for f in r.new_findings[:3])
            if len(r.new_findings) > 3:
                found += f"; … {len(r.new_findings) - 3} more"
            lines.append(f"| `{r.commit[:7]}` | {_cell(', '.join(r.agents))} | "
                         f"{_state(r.before_gate, r.before_score)} → "
                         f"{_state(r.after_gate, r.after_score)}"
                         f"{mark} | {found or 'none'}{_gap(r)} |")  # fmt: skip
    lines += [f"- {p}" for p in report.problems]
    lines += ["", "Read from commit identities, `Co-authored-by:` and `Forge-Agent:` trailers and "
              "line records; these are claims until commits are signed. *unknown* means no agent "
              "evidence, never assumed human.", "", "</details>", ""]  # fmt: skip
    return "\n".join(lines)
