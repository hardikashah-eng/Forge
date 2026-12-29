"""The agent registry: who may open PRs, on what evidence, and what they did since.

A registry is a Git repository the organisation owns. Its default branch is the record:

    registry.yaml                 thresholds, signature rule, what happens to unknown agents
    allowed_signers               SSH keys allowed to sign qualification reports
    agents/<agent>/0001-register.yaml, 0002-qualify.yaml, ...   append-only entries
    reports/<fingerprint>/        each qualification report, its signature and patches
    track/<agent>.jsonl           one line per merged PR (append-only)

Entries are never edited: a status change is a new entry. An entry takes effect when code
owners merge the PR that adds it, so the merged PR is the approval record.
`forge registry verify` enforces all of this in the registry's own CI.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from pydantic import BaseModel, Field, ValidationError

from forge import immutable, qualify
from forge.qualify import Report, Thresholds

Kind = Literal["register", "qualify", "requalify", "suspend", "retire"]
Status = Literal["registered", "onboarded", "rejected", "suspended", "retired"]
GateLevel = Literal["pass", "review", "block"]


class Config(BaseModel):
    """``registry.yaml``."""

    name: str
    thresholds: Thresholds = Field(default_factory=Thresholds)
    require_signature: bool = False
    allowed_signers: str = "allowed_signers"
    unregistered_agent: GateLevel = "block"  # a PR from an agent with no current entry
    expiry_days: int | None = 180  # an onboarding lapses after this long; None: never
    max_cost_ratio: float | None = None  # vs the median onboarded agent on the same suite


class Identity(BaseModel):
    vendor: str = ""
    model: str = ""
    version: str
    harness: str = ""
    owner: str  # the accountable person or team
    logins: list[str] = Field(default_factory=list)  # accounts its PRs come from


class Qualification(BaseModel):
    """What an onboarding decision rests on (a summary; the full report is in reports/)."""

    report: str  # path in the registry
    fingerprint: str
    suite: str
    suite_fingerprint: str
    isolation: str
    rates: dict[str, str]  # set -> "passed/total"
    qualified: bool
    reasons: list[str] = Field(default_factory=list)
    total_tokens: int = 0
    total_cost_usd: float | None = None
    cost_per_solved_case_usd: float | None = None
    total_seconds: float = 0
    signed_by: str | None = None


class Decision(BaseModel):
    status: Status
    tier: str | None = None
    risk_budget: int | None = None  # highest Risk score its PRs may carry
    expires: str | None = None  # ISO date
    reason: str = ""


class Entry(BaseModel):
    seq: int
    kind: Kind
    agent: str
    date: str
    by: str  # who ran the command (the approval is the merge of its PR)
    identity: Identity | None = None
    qualification: Qualification | None = None
    decision: Decision


class AgentStatus(BaseModel):
    agent: str
    status: Status
    identity: Identity | None
    tier: str | None
    risk_budget: int | None
    expires: str | None
    qualification: Qualification | None
    entries: int


class RegistryError(ValueError):
    """A registry action that the record doesn't allow."""


# ── reading ─────────────────────────────────────────────────────────────────────────


def load_config(root: Path) -> Config:
    path = root / "registry.yaml"
    if not path.is_file():
        raise RegistryError(f"{root}: not a registry (no registry.yaml); run `forge registry init`")
    return Config.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def entries(root: Path, agent: str | None = None) -> list[Entry]:
    """Every entry (or one agent's), in order."""
    base = root / "agents"
    dirs = [base / agent] if agent else sorted(p for p in base.glob("*") if p.is_dir())
    out: list[Entry] = []
    for directory in dirs:
        for path in sorted(directory.glob("*.yaml")):
            out.append(Entry.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))))
    return sorted(out, key=lambda e: (e.agent, e.seq))


def fold(history: list[Entry]) -> AgentStatus:
    """An agent's current status from its entries."""
    status = AgentStatus(agent=history[0].agent, status="registered", identity=None, tier=None,
                         risk_budget=None, expires=None, qualification=None,
                         entries=len(history))  # fmt: skip
    for e in history:
        status.status = e.decision.status
        status.identity = e.identity or status.identity
        if e.qualification:
            status.qualification = e.qualification
        if e.kind in ("qualify", "requalify"):
            status.tier, status.risk_budget = e.decision.tier, e.decision.risk_budget
            status.expires = e.decision.expires
    return status


def agents(root: Path) -> list[AgentStatus]:
    by_agent: dict[str, list[Entry]] = {}
    for e in entries(root):
        by_agent.setdefault(e.agent, []).append(e)
    return [fold(h) for _, h in sorted(by_agent.items())]


def status(root: Path, agent: str) -> AgentStatus | None:
    history = entries(root, agent) if (root / "agents" / agent).is_dir() else []
    return fold(history) if history else None


def track(root: Path, agent: str) -> list[dict[str, Any]]:
    path = root / "track" / f"{agent}.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _read_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:  # missing, unreadable, not UTF-8 or not JSON
        raise RegistryError(f"can't read the {what} {path}: {err}") from err


_JSON_KIND = {list: "an array", str: "a string", int: "a number", float: "a number",
              bool: "a boolean", type(None): "null"}  # fmt: skip


def _scorecard(path: Path) -> dict[str, Any]:
    """A ``forge score --json`` card, checked before it becomes a track-record line.

    The track is append-only (``verify`` refuses a removed line), so a card that isn't a
    scorecard (the effort JSON passed by mistake, a hand-edited file) is refused with a
    RegistryError rather than written as a line with no gate, or crashing half-way.
    """
    card = _read_json(path, "scorecard")
    problem = None
    if not isinstance(card, dict):
        problem = f"is {_JSON_KIND.get(type(card), 'not an object')}, not a JSON object"
    elif card.get("gate") not in ("pass", "review", "block"):
        problem = f"has no gate of pass, review or block (gate: {card.get('gate')!r})"
    elif not isinstance(dimensions := card.get("dimensions", []), list):
        problem = f"has dimensions that are {_JSON_KIND.get(type(dimensions), 'an object')}"
    else:
        bad = [i for i, d in enumerate(dimensions)
               if not isinstance(d, dict) or not isinstance(d.get("id"), str)]  # fmt: skip
        if bad:
            problem = f"has dimension(s) at position {', '.join(map(str, bad))} without a string id"
    if problem:
        raise RegistryError(f"scorecard {path} {problem}; pass `forge score --json` output")
    return cast(dict[str, Any], card)


# ── writing ─────────────────────────────────────────────────────────────────────────


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def _write(root: Path, entry: Entry) -> Path:
    path = root / "agents" / entry.agent / f"{entry.seq:04d}-{entry.kind}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise RegistryError(f"{path} already exists; entries are never rewritten")
    data = entry.model_dump(mode="json", exclude_none=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path


def _next_seq(root: Path, agent: str) -> int:
    history = entries(root, agent) if (root / "agents" / agent).is_dir() else []
    return history[-1].seq + 1 if history else 1


def _check_name(agent: str) -> None:
    if not agent or not all(ch.isalnum() or ch in "-_." for ch in agent) or agent[0] == ".":
        raise RegistryError(f"agent name {agent!r}: use letters, digits, '-', '_' and '.'")


def init(root: Path, name: str) -> list[Path]:
    """Create a registry (files only; commit and protect it like any repo)."""
    root.mkdir(parents=True, exist_ok=True)
    if (root / "registry.yaml").exists():
        raise RegistryError(f"{root} is already a registry")
    files = {
        "registry.yaml": yaml.safe_dump(
            Config(name=name).model_dump(mode="json"), sort_keys=False
        ),  # fmt: skip
        "allowed_signers": "# <principal> <ssh public key>, one per line (ssh-keygen -Y)\n",
        "README.md": _README.format(name=name),
        ".github/workflows/registry-verify.yml": _VERIFY_WORKFLOW,
        ".github/CODEOWNERS": "# Every entry is an approval: list who may approve agents.\n"
        "* @your-org/agent-approvers\n",
        "agents/.gitkeep": "",
        "reports/.gitkeep": "",
        "track/.gitkeep": "",
    }
    written = []
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def register(root: Path, agent: str, identity: Identity, by: str) -> Path:
    """Step 1: record who the agent is and who answers for it."""
    load_config(root)
    _check_name(agent)
    if (root / "agents" / agent).is_dir():
        raise RegistryError(f"{agent} is already registered; a new version is a requalification")
    if not identity.logins:
        raise RegistryError("give at least one login its PRs come from (--login)")
    taken = {login: a.agent for a in agents(root) if a.identity and a.status != "retired"
             for login in a.identity.logins}  # a retired agent's logins are free  # fmt: skip
    clash = [f"{login} ({taken[login]})" for login in identity.logins if login in taken]
    if clash:
        raise RegistryError(f"logins already belong to another agent: {', '.join(clash)}")
    entry = Entry(seq=1, kind="register", agent=agent, date=_today(), by=by, identity=identity,
                  decision=Decision(status="registered", reason="identity registered"))  # fmt: skip
    return _write(root, entry)


def _peer_cost(root: Path, suite_fingerprint: str, exclude: str) -> float | None:
    """Median cost per solved case of onboarded agents qualified on the same suite."""
    costs = sorted(
        a.qualification.cost_per_solved_case_usd
        for a in agents(root)
        if a.agent != exclude and a.status == "onboarded" and a.qualification
        and a.qualification.suite_fingerprint == suite_fingerprint
        and a.qualification.cost_per_solved_case_usd is not None
    )  # fmt: skip
    if not costs:
        return None
    middle = len(costs) // 2
    return costs[middle] if len(costs) % 2 else (costs[middle - 1] + costs[middle]) / 2


def judge(root: Path, report: Report, agent: str) -> tuple[bool, list[str]]:
    """Re-check a report against this registry's thresholds (they may be stricter)."""
    config = load_config(root)
    ok, reasons = qualify.verdict(
        report.sets, report.isolation, config.thresholds, report.check_network
    )
    if config.max_cost_ratio is not None and report.effort.cost_per_solved_case_usd is not None:
        peers = _peer_cost(root, str(report.suite["fingerprint"]), agent)
        cost = report.effort.cost_per_solved_case_usd
        if peers and cost > peers * config.max_cost_ratio:
            ok = False
            reasons.append(f"cost per solved case ${cost:.4f} is over {config.max_cost_ratio}× "
                           f"the onboarded agents' median (${peers:.4f})")  # fmt: skip
    return ok, reasons


def onboard(
    root: Path,
    report_dir: Path,
    by: str,
    tier: str | None = None,
    risk_budget: int | None = None,
    record_rejection: bool = False,
    signed_by: str | None = None,
) -> Path:
    """Steps 3 and 5: add a qualification (or requalification) entry backed by a report."""
    config = load_config(root)
    report = qualify.load_report(report_dir / "report.json")
    agent = report.agent.name
    current = status(root, agent)
    if current is None:
        raise RegistryError(f"{agent} isn't registered; run `forge agent register` first")
    if current.status == "retired":
        raise RegistryError(f"{agent} is retired; register it under a new name")
    if config.require_signature:
        if not signed_by:
            raise RegistryError("this registry requires a signed report (--signed-by)")
        if not qualify.verify_signature(report_dir / "report.json",
                                        root / config.allowed_signers, signed_by):  # fmt: skip
            raise RegistryError(f"the report's signature doesn't verify for {signed_by}")
    ok, reasons = judge(root, report, agent)
    if not ok and not record_rejection:
        raise RegistryError("the report doesn't qualify the agent: " + "; ".join(reasons)
                            + " (use --record-rejection to record the rejection)")  # fmt: skip
    stored = root / "reports" / report.fingerprint[:16]
    if not stored.exists():  # the evidence, without agent logs (they may hold secrets)
        shutil.copytree(report_dir, stored, ignore=shutil.ignore_patterns("logs"))
    assert current.identity is not None  # noqa: S101 - every agent starts with a register entry
    identity = current.identity.model_copy(
        update={"version": report.agent.version,
                "model": report.agent.model or current.identity.model,
                "vendor": report.agent.vendor or current.identity.vendor}
    )  # fmt: skip
    expires = None
    if ok and config.expiry_days:
        expires = (date.fromisoformat(_today()) + timedelta(days=config.expiry_days)).isoformat()
    summary = Qualification(
        report=f"reports/{report.fingerprint[:16]}/report.json",
        fingerprint=report.fingerprint,
        suite=f"{report.suite['name']}.v{report.suite['version']}",
        suite_fingerprint=str(report.suite["fingerprint"]),
        isolation=report.isolation,
        rates={k: f"{v.passed}/{v.total}" for k, v in report.sets.items()},
        qualified=ok,
        reasons=reasons,
        total_tokens=report.effort.total_tokens,
        total_cost_usd=report.effort.total_cost_usd,
        cost_per_solved_case_usd=report.effort.cost_per_solved_case_usd,
        total_seconds=report.effort.total_seconds,
        signed_by=signed_by,
    )
    kind: Kind = "requalify" if current.qualification else "qualify"
    entry = Entry(
        seq=_next_seq(root, agent), kind=kind, agent=agent, date=_today(), by=by,
        identity=identity, qualification=summary,
        decision=Decision(status="onboarded" if ok else "rejected", tier=tier if ok else None,
                          risk_budget=risk_budget if ok else None, expires=expires,
                          reason="qualified" if ok else "; ".join(reasons)),
    )  # fmt: skip
    return _write(root, entry)


def change_status(root: Path, agent: str, kind: Literal["suspend", "retire"], reason: str,
                  by: str) -> Path:  # fmt: skip
    """Suspend or retire an agent; both need a reason."""
    current = status(root, agent)
    if current is None:
        raise RegistryError(f"{agent} isn't registered")
    if not reason.strip():
        raise RegistryError("a suspension or retirement needs a reason")
    if current.status == "retired":
        raise RegistryError(f"{agent} is already retired")
    new: Status = "suspended" if kind == "suspend" else "retired"
    entry = Entry(seq=_next_seq(root, agent), kind=kind, agent=agent, date=_today(), by=by,
                  decision=Decision(status=new, reason=reason))  # fmt: skip
    return _write(root, entry)


def record(root: Path, agent: str, line: dict[str, Any]) -> Path:
    """Step 5: append one merged PR to the agent's track record."""
    if status(root, agent) is None:
        raise RegistryError(f"{agent} isn't registered")
    path = root / "track" / f"{agent}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"date": _today(), **line}, sort_keys=True) + "\n"
    if _lacks_final_newline(path):
        # Someone saved the file without its last newline (an editor, a web edit): end
        # that line first, or the new record joins it and the track no longer parses.
        text = "\n" + text
    with path.open("a", encoding="utf-8") as out:
        out.write(text)
    return path


def _lacks_final_newline(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    with path.open("rb") as existing:
        existing.seek(-1, 2)
        return existing.read(1) != b"\n"


def track_line(scorecard_path: Path, effort_path: Path | None, repository: str,
               pr: int) -> dict[str, Any]:  # fmt: skip
    """A track-record line from a scorecard (and optional effort) JSON."""
    card = _scorecard(scorecard_path)
    line: dict[str, Any] = {
        "repository": repository, "pr": pr, "head": card.get("head"),
        "gate": card.get("gate"), "fingerprint": card.get("fingerprint"),
        "scores": {d["id"]: d.get("score") for d in card.get("dimensions", [])},
    }  # fmt: skip
    if effort_path is not None:
        line["effort"] = _read_json(effort_path, "effort JSON")
    return line


# ── using it at the gate ────────────────────────────────────────────────────────────


def _login_holders(statuses: list[AgentStatus], login: str) -> list[AgentStatus]:
    """The agents whose identity lists ``login``, the ones not retired first.

    A retired agent's logins are free for a new registration (a retired agent comes back
    under a new name, and its bot account usually stays the same), so the same login can
    sit in a retired agent's record and in its successor's.
    """
    held = [a for a in statuses if a.identity and login in a.identity.logins]
    return sorted(held, key=lambda a: a.status == "retired")  # stable: registry order within


class Check(BaseModel):
    login: str
    agent: str | None
    allowed: bool
    gate: GateLevel
    message: str
    tier: str | None = None
    risk_budget: int | None = None  # the gate blocks a PR whose Risk is above this


def check(root: Path, login: str, version: str | None = None, today: str | None = None) -> Check:
    """Whether a PR author may have its PR merged, by the registry's current record.

    A login the registry doesn't know is treated as an unregistered agent (the gate level
    is ``unregistered_agent``); people who aren't agents should simply never be passed in.
    """
    config = load_config(root)
    today = today or _today()
    holders = _login_holders(agents(root), login)
    live = [a for a in holders if a.status != "retired"]
    if len(live) > 1:  # two registrations raced each other: don't guess which one it is
        return Check(login=login, agent=live[0].agent, allowed=False, gate="block",
                     message=f"{login} belongs to several agents "
                     f"({', '.join(a.agent for a in live)}); retire all but one")  # fmt: skip
    match = holders[0] if holders else None
    if match is None:
        return Check(login=login, agent=None, allowed=config.unregistered_agent == "pass",
                     gate=config.unregistered_agent,
                     message=f"{login} is not a registered agent")  # fmt: skip
    problem = None
    if match.status != "onboarded":
        problem = f"{match.agent} is {match.status}"
    elif match.expires and today > match.expires:
        problem = f"{match.agent}'s qualification expired on {match.expires}; requalify it"
    elif version and match.identity and version != match.identity.version:
        problem = (f"{match.agent} {version} isn't qualified (qualified version: "
                   f"{match.identity.version}); requalify it")  # fmt: skip
    if problem:
        return Check(login=login, agent=match.agent, allowed=False, gate="block", message=problem)
    return Check(login=login, agent=match.agent, allowed=True, gate="pass",
                 message=f"{match.agent} {match.identity.version if match.identity else ''} is "
                 f"onboarded (tier {match.tier or 'default'})", tier=match.tier,
                 risk_budget=match.risk_budget)  # fmt: skip


# ── keeping it honest ───────────────────────────────────────────────────────────────


def verify(root: Path, base: str | None = None, head: str = "HEAD") -> list[str]:
    """Every rule the registry's history breaks; empty means it is sound.

    Checks the files at ``root``; with ``base``, also that nothing merged at ``base`` was
    edited or removed (track records may only grow).
    """
    problems: list[str] = []
    try:
        config = load_config(root)
    except (RegistryError, ValidationError) as err:
        return [str(err)]
    if base is not None:
        problems += immutable.changed_locked_files(
            root, base, head, ["agents", "reports", "track", "allowed_signers"],
            locked=lambda p: not p.endswith(".gitkeep"),
            may_append=lambda p: p.startswith("track/") or p == "allowed_signers",
        )  # fmt: skip
    for directory in sorted(p for p in (root / "agents").glob("*") if p.is_dir()):
        problems += _verify_agent(root, directory, config)
    return problems


def _verify_agent(root: Path, directory: Path, config: Config) -> list[str]:
    problems: list[str] = []
    history: list[Entry] = []
    for i, path in enumerate(sorted(directory.glob("*.yaml")), start=1):
        rel = path.relative_to(root).as_posix()
        try:
            e = Entry.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (ValidationError, yaml.YAMLError) as err:
            problems.append(f"{rel}: not a valid entry ({str(err).splitlines()[0]})")
            continue
        if path.name != f"{e.seq:04d}-{e.kind}.yaml" or e.seq != i or e.agent != directory.name:
            problems.append(f"{rel}: name, sequence or agent doesn't match its contents")
        if i == 1 and e.kind != "register":
            problems.append(f"{rel}: an agent's first entry must register it")
        if e.qualification:
            problems += _verify_qualification(root, rel, e, config)
        history.append(e)
    return problems


def _verify_qualification(root: Path, rel: str, e: Entry, config: Config) -> list[str]:
    q = e.qualification
    assert q is not None  # noqa: S101 - called only for entries with a qualification
    report_path = root / q.report
    if not report_path.is_file():
        return [f"{rel}: its report {q.report} is missing"]
    try:
        report = qualify.load_report(report_path)
    except (ValueError, ValidationError) as err:
        return [f"{rel}: {err}"]
    problems = []
    if report.fingerprint != q.fingerprint or report.agent.name != e.agent:
        problems.append(f"{rel}: the report is not the one this entry was made from")
    if e.decision.status == "onboarded":
        ok, reasons = qualify.verdict(
            report.sets, report.isolation, config.thresholds, report.check_network
        )
        if not ok:
            problems.append(f"{rel}: onboarded, but the report doesn't qualify: "
                            + "; ".join(reasons))  # fmt: skip
    if config.require_signature and not (
        q.signed_by and qualify.verify_signature(report_path, root / config.allowed_signers,
                                                 q.signed_by)
    ):  # fmt: skip
        problems.append(f"{rel}: the report's signature doesn't verify")
    return problems


def git_commit(root: Path, message: str, branch: str | None = None) -> None:
    """Commit the registry change on a new branch (ready to push for review)."""

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    if branch:
        git("checkout", "-q", "-b", branch)
    git("add", "-A")
    git("commit", "-q", "-m", message)


_README = """# {name}: agent registry

Which coding agents may open pull requests, on what evidence, and what they have done
since. Managed with [Forge](https://github.com/hardikashah-eng/forge):

```bash
forge agent register --registry . --name <agent> --version <v> --owner <team> --login <bot>
forge agent qualify  --agent "<launch command>" --name <agent> --version <v> \\
                     --suite <suite dir> --out out/ --sandbox-user forge-sandbox
forge agent onboard  --registry . --report out/
forge agent show     --registry . <agent>
```

Every change is a pull request: merging it is the approval. Entries are never edited,
and `forge registry verify` (in CI) rejects any PR that changes one.
"""

_VERIFY_WORKFLOW = """name: Registry verify
on:
  pull_request:
permissions:
  contents: read
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install --quiet "forge-pr @ git+https://github.com/hardikashah-eng/forge"
      - run: forge registry verify --registry . --base "origin/${{ github.base_ref }}"
"""
