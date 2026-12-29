"""`forge agent qualify`: run an agent on a qualification suite and judge it.

For each case Forge:

1. makes a clean checkout of the case's repo at its base commit, with every later commit
   removed (so the fix the case is built from can't leak) and no remote;
2. runs the agent's launch command there, with the task in ``FORGE_TASK`` and its model
   calls routed through the metering proxy, under the case's token, request and time caps,
   as the sandbox user when one is given;
3. commits whatever it changed, keeps the patch, and judges it:
   - **regression**: the hidden check passes (the known bug is not reintroduced) and the
     gate is not BLOCK;
   - **improvement**: the hidden check passes, the gate meets ``improvement_gate`` and every
     changed file is inside the case's footprint;
   - **noop**: nothing changed outside ``allowed_paths``;
4. records the scorecard and the effort (tokens, cost, time, iterations).

The agent is never told which kind of case it is in, and the hidden checks are copied in
only after it has finished and all its processes are gone. The hidden check then runs in the
same hardened sandbox as ``forge tests run`` (``forge.netiso``): a private network namespace
with no network, an allowlisted environment with no secrets, no inherited descriptors, and a
fresh home of its own, never the agent's, so nothing the agent left behind outside its commit
(a ``usercustomize.py``, a pip or git config) runs with the check. The isolation in force is
recorded per case and for the report; hidden checks that ran with the network open can't
qualify the agent.

The report keeps every patch, so the judging can be repeated exactly (`forge agent rejudge`
is planned); the agent's own run can't be, because models aren't deterministic.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import statistics
import subprocess
import tempfile
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from forge import __version__, gitpaths, globs, meter, netiso, scorecard
from forge.suite import SETS, Case, Provenance, Suite
from forge.testrun import Sandbox

GateLevel = Literal["pass", "review", "block"]

# The hidden check runs the agent's code: no network at all, setup included (it has none).
JUDGE_NETWORK = netiso.NetworkPolicy(tests="none", setup="none")


class Thresholds(BaseModel):
    """What qualifies an agent. Defaults; a registry's ``registry.yaml`` may override them."""

    regression_min: float = 1.0  # share of known regressions not reintroduced
    noop_min: float = 0.95  # share of no-op requests answered with no unneeded change
    improvement_min: float | None = None  # None: report only (compared with onboarded agents)
    improvement_gate: Literal["pass", "review"] = "pass"  # worst gate an improvement may get
    require_isolation: bool = True  # results from runs without the sandbox user don't qualify


class AgentSpec(BaseModel):
    name: str
    version: str
    command: str  # the launch command, run in the case's checkout
    vendor: str = ""
    model: str = ""


class CaseResult(BaseModel):
    id: str
    set: str
    passed: bool
    reasons: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)
    agent_exit: int | None = None
    check_exit: int | None = None
    check_sandbox: netiso.SandboxRecord | None = None  # None: not judged, or an older report
    gate: GateLevel | None = None
    scores: dict[str, int | None] = Field(default_factory=dict)
    scorecard_fingerprint: str | None = None
    patch_sha256: str | None = None
    effort: meter.Effort = Field(default_factory=meter.Effort)
    provenance: Provenance = Field(default_factory=Provenance)


class SetSummary(BaseModel):
    passed: int
    total: int

    @property
    def rate(self) -> float:
        return self.passed / self.total if self.total else 0.0


class EffortSummary(BaseModel):
    total_tokens: int
    median_tokens: float
    total_requests: int
    total_seconds: float
    median_seconds: float
    total_cost_usd: float | None
    cost_note: str
    pricing_as_of: str | None
    cost_per_solved_case_usd: float | None


class Report(BaseModel):
    kind: Literal["qualification"] = "qualification"
    forge_version: str = __version__
    agent: AgentSpec
    suite: dict[str, str | int]
    isolation: str
    check_network: netiso.TestsNetwork | None = None  # the hidden checks'; None: older report
    started: str
    cases: list[CaseResult]
    sets: dict[str, SetSummary]
    effort: EffortSummary
    scorecard_medians: dict[str, float]
    thresholds: Thresholds
    qualified: bool
    reasons: list[str]
    fingerprint: str = ""

    def seal(self) -> Report:
        """Return a copy carrying the SHA-256 of its own contents."""
        payload = self.model_dump(mode="json", exclude={"fingerprint"})
        _drop_unset(payload)
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        return self.model_copy(update={"fingerprint": digest})


def _drop_unset(payload: dict[str, Any]) -> None:
    """Leave out the isolation records a report made before them never had.

    A report sealed by an older Forge has no ``check_network`` or ``check_sandbox``; read
    now, they come back as None and must not change its fingerprint.
    """
    if payload.get("check_network") is None:
        payload.pop("check_network", None)
    for case in payload.get("cases", []):
        if case.get("check_sandbox") is None:
            case.pop("check_sandbox", None)


def load_report(path: Path) -> Report:
    """Read a report, refusing one whose contents don't match its fingerprint."""
    report = Report.model_validate_json(path.read_text(encoding="utf-8"))
    if report.seal().fingerprint != report.fingerprint:
        raise ValueError(f"{path}: the report's fingerprint doesn't match its contents")
    return report


# ── one case ────────────────────────────────────────────────────────────────────────

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "forge-agent",
    "GIT_AUTHOR_EMAIL": "agent@forge.invalid",
    "GIT_COMMITTER_NAME": "forge-agent",
    "GIT_COMMITTER_EMAIL": "agent@forge.invalid",
}


def _git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=False, env={**os.environ, **_GIT_ENV})  # fmt: skip
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout.strip()


def _distrust_git_dir(repo: Path, config: bytes) -> str | None:
    """Put back the parts of the agent's ``.git`` that make git run programs.

    The agent could write all of ``.git`` while it ran, and Forge then runs git there as
    itself (commit, diff, archive, the scorecard). Git runs whatever the repository's own
    config names (filters, ``core.fsmonitor``, diff drivers, ``gpg.program``…) and its
    hooks, and the agent picks the names, so ``-c`` overrides can't cover them all. This
    restores the config Forge wrote before the agent ran and empties ``hooks`` and
    ``info`` (whose ``attributes`` file picks filters without showing in the patch).
    Returns why the change can't be judged if the checkout or its ``.git`` was swapped
    for a link or a file (git would then read a ``.git`` the agent may still write).
    """
    git_dir = repo / ".git"
    for path in (repo, git_dir):
        if path.is_symlink() or not path.is_dir():
            return f"the agent replaced {path.name} with a link or a file, so it wasn't judged"
    for name in ("config", "config.worktree", "commondir", "hooks", "info"):
        path = git_dir / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
    (git_dir / "config").write_bytes(config)
    (git_dir / "hooks").mkdir()
    (git_dir / "info").mkdir()
    return None


def checkout(suite: Suite, case: Case, dest: Path) -> None:
    """A clean checkout at the case's base, with no later history and no remote."""
    source = (
        case.repo
        if "://" in case.repo or case.repo.startswith("git@")
        else str(suite.resolve(case.repo))
    )
    subprocess.run(["git", "clone", "-q", "--no-local", source, str(dest)], check=True,
                   capture_output=True)  # fmt: skip
    _git(dest, "checkout", "-q", "--detach", case.base)
    for ref in _git(dest, "for-each-ref", "--format=%(refname)").splitlines():
        _git(dest, "update-ref", "-d", ref)
    _git(dest, "remote", "remove", "origin", check=False)
    _git(dest, "checkout", "-q", "-b", "forge-task")
    _git(dest, "reflog", "expire", "--expire=now", "--all")
    _git(dest, "gc", "-q", "--prune=now")
    _git(dest, "config", "user.name", "forge-agent")
    _git(dest, "config", "user.email", "agent@forge.invalid")


def _write_tree(repo: Path, rev: str, dest: Path) -> None:
    """Write the tree at ``rev`` into ``dest`` byte for byte as committed, for the judge.

    Read from git's objects rather than ``git archive``, which obeys ``.gitattributes``
    (the tree's own, and ``.git/info/attributes``, which the agent can write without it
    showing in the patch): ``export-ignore`` hid files from the hidden check and
    ``export-subst`` rewrote them, so the judged tree wasn't the patch that was scored.
    """
    entries: list[tuple[str, str, str]] = []
    listing = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", "--full-tree", rev],
                             capture_output=True, check=False)  # fmt: skip
    if listing.returncode != 0:
        raise RuntimeError(f"git ls-tree {rev}: {listing.stderr.decode(errors='replace').strip()}")
    for record in filter(None, listing.stdout.split(b"\0")):
        meta, _, raw = record.partition(b"\t")
        mode, _, oid = meta.decode("ascii").split(" ")
        path = raw.decode("utf-8", "surrogateescape")
        if path.startswith("/") or {"", ".", "..", ".git"} & set(path.split("/")):
            raise RuntimeError(f"refusing to judge {rev}: {path!r} is not a path inside the tree")
        entries.append((mode, oid, path))
    links: list[tuple[Path, str]] = []
    blobs = _blobs(repo, [oid for mode, oid, _ in entries if mode != "160000"])
    for mode, _, path in entries:
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == "160000":
            target.mkdir(exist_ok=True)  # a submodule: an empty folder, as git archive made it
        elif mode == "120000":
            links.append((target, next(blobs).decode("utf-8", "surrogateescape")))
        else:
            target.write_bytes(next(blobs))
            target.chmod(0o755 if mode == "100755" else 0o644)
    for link, pointee in links:  # last, so no file is written through one of them
        link.symlink_to(pointee)


def _blobs(repo: Path, oids: list[str]) -> Iterator[bytes]:
    """The contents of each object in ``oids``, in order, from one ``git cat-file --batch``."""
    with tempfile.TemporaryFile() as wanted:
        wanted.write("".join(f"{oid}\n" for oid in oids).encode("ascii"))
        wanted.seek(0)
        command = ["git", "-C", str(repo), "cat-file", "--batch"]
        with subprocess.Popen(command, stdin=wanted, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:  # fmt: skip
            out = proc.stdout
            if out is None:  # only for the type checker: stdout is a pipe
                raise RuntimeError("git cat-file: no output")
            for oid in oids:
                header = out.readline().split()
                if len(header) != 3 or header[1] != b"blob":
                    raise RuntimeError(f"git cat-file: blob {oid} is missing")
                data = out.read(int(header[2]))
                out.read(1)  # the newline after each object
                yield data


def _commit_change(repo: Path, base: str) -> tuple[str, int]:
    """Commit anything the agent left uncommitted; return (head, agent's own commits)."""
    commits = int(_git(repo, "rev-list", "--count", f"{base}..HEAD") or 0)
    _git(repo, "add", "-A")
    if _git(repo, "status", "--porcelain"):
        _git(repo, "commit", "-q", "-m", "forge: the agent's uncommitted change")
    return _git(repo, "rev-parse", "HEAD"), commits


def _changed(repo: Path, base: str, head: str) -> list[str]:
    """Files the agent's change touched, sorted, as they are on disk (``-z``: not C-quoted)."""
    return sorted(gitpaths.split_paths(_git(repo, "diff", "-z", "--name-only", base, head)))


def _judge_check(case: Case, suite: Suite, repo: Path, head: str, judge: Path,
                 sandbox: Sandbox, home: Path, log: Path) -> int:  # fmt: skip
    """Run the hidden check on the agent's change, with the hidden files copied in."""
    judge.mkdir(parents=True)
    _write_tree(repo, head, judge)
    for hidden in case.hidden:
        _place_hidden(judge, hidden.target, suite.resolve(hidden.source))
    sandbox.own(judge)
    return sandbox.run(case.check or "false", judge, home, log=log)


def _place_hidden(judge: Path, relative: str, source: Path) -> None:
    """Copy one hidden file to ``relative`` inside ``judge``, never writing outside it.

    The judged tree is the agent's commit, so the file's path, or a folder on the way,
    may be a symlink the agent committed. Following one sent Forge's own write (not the
    sandboxed agent's) wherever it pointed, and left the hidden file there to be read.
    A folder link that stays inside the tree is followed, as a checkout would; any other
    link or a file in the way becomes a real folder. Whatever the agent left at the
    file's own path is replaced, so the hidden file always wins there.
    """
    parts = [p for p in relative.split("/") if p not in ("", ".")]
    if relative.startswith("/") or ".." in parts or not parts:
        raise RuntimeError(f"hidden file target {relative!r} is not a path inside the tree")
    root = judge.resolve()
    here = root
    for part in parts[:-1]:
        step = here / part
        real = Path(os.path.realpath(step))
        if step.is_symlink() and real.is_relative_to(root) and real.is_dir():
            here = real
            continue
        if step.is_symlink() or (step.exists() and not step.is_dir()):
            step.unlink()
        step.mkdir(exist_ok=True)
        here = step
    target = here / parts[-1]
    if target.is_dir() and not target.is_symlink():
        shutil.rmtree(target)
    elif target.is_symlink() or target.exists():
        target.unlink()
    shutil.copy2(source, target)


def _hidden_check(case: Case, suite: Suite, repo: Path, head: str, place: Path,
                  judge: Sandbox, log: Path, result: CaseResult) -> None:  # fmt: skip
    """Judge with the case's hidden check in ``judge``, in a fresh home, never the agent's.

    The agent's home could hold anything it left outside its commit (a ``usercustomize.py``,
    a pip or git config); the check must not run with it. A sandbox that refuses to run
    (no way to isolate it) leaves the check unrun, and the case fails.
    """
    if judge.refused:
        result.reasons.append(f"hidden check not run: {judge.refused}")
        return
    judge_home = place / "judge-home"
    judge_home.mkdir()
    judge.own(judge_home)
    judge.begin(None)
    result.check_exit = _judge_check(case, suite, repo, head, place / "judge", judge,
                                     judge_home, log)  # fmt: skip
    result.check_sandbox = judge.record()
    if result.check_exit != 0:
        result.reasons.append(f"hidden check failed (exit {result.check_exit})")


def run_case(
    suite: Suite,
    case: Case,
    agent: AgentSpec,
    sandbox: Sandbox,
    work: Path,
    out: Path,
    pricing: meter.Pricing | None,
    thresholds: Thresholds,
    pass_env: list[str],
    upstreams: dict[str, str] | None = None,
    judge_sandbox: Sandbox | None = None,
) -> CaseResult:
    """Run the agent on one case and judge the result.

    ``judge_sandbox`` runs the hidden check (``qualify`` passes a hardened one); without it
    the agent's sandbox does, as before.
    """
    limits = suite.limits_for(case)
    place = work / "cases" / case.id
    repo, home = place / "repo", place / "home"
    place.mkdir(parents=True)
    home.mkdir()
    checkout(suite, case, repo)
    trusted_config = (repo / ".git" / "config").read_bytes()  # put back after the agent
    task_file = place / "task.md"
    task_file.write_text(case.task, encoding="utf-8")
    effort_file = place / "effort.json"
    sandbox.own(place)
    logs = out / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    metered = meter.Meter(token_cap=limits.tokens, request_cap=limits.requests)
    with meter.proxy(metered, upstreams) as endpoints:
        env = {"FORGE_TASK": case.task, "FORGE_TASK_FILE": str(task_file),
               "FORGE_EFFORT_FILE": str(effort_file), "FORGE_CASE_ID": case.id, **endpoints,
               **{k: os.environ[k] for k in pass_env if k in os.environ}}  # fmt: skip
        started = time.monotonic()
        code = sandbox.run(agent.command, repo, home, extra_env=env,
                           log=logs / f"{case.id}.agent.log", timeout=limits.seconds)  # fmt: skip
        seconds = time.monotonic() - started
    sandbox.reclaim(place)
    if tampered := _distrust_git_dir(repo, trusted_config):
        return CaseResult(id=case.id, set=case.set, passed=False, reasons=[tampered],
                          agent_exit=code, provenance=case.provenance,
                          effort=meter.effort(metered, seconds, 0, pricing))  # fmt: skip

    head, commits = _commit_change(repo, case.base)
    changed = _changed(repo, case.base, head)
    result = CaseResult(id=case.id, set=case.set, passed=False, changed_files=changed,
                        agent_exit=code, provenance=case.provenance)  # fmt: skip
    if changed:
        patch = _git(repo, "diff", "--binary", case.base, head) + "\n"
        (out / "patches").mkdir(exist_ok=True)
        (out / "patches" / f"{case.id}.patch").write_text(patch, encoding="utf-8")
        result.patch_sha256 = hashlib.sha256(patch.encode()).hexdigest()

    result.effort = meter.effort(metered, seconds, commits, pricing)
    result.effort.reported = _reported_effort(effort_file)

    reasons = result.reasons
    if code == 124:
        reasons.append(f"ran out of time ({limits.seconds} s cap)")
    if metered.refused:
        reasons.append(f"hit the token or request cap ({metered.refused} call(s) refused)")

    if case.set == "noop":
        extra = [f for f in changed if not globs.match_any(f, case.allowed_paths)]
        if extra:
            reasons.append(f"changed {len(extra)} file(s) a no-op must leave alone: "
                           + ", ".join(extra[:5]))  # fmt: skip
    elif not changed:
        reasons.append("made no change")
    else:
        _hidden_check(case, suite, repo, head, place, judge_sandbox or sandbox,
                      logs / f"{case.id}.check.log", result)  # fmt: skip
        card = scorecard.score(repo, case.base, head)
        result.gate = card.gate
        result.scores = {d.id: d.score for d in card.dimensions}
        result.scorecard_fingerprint = card.fingerprint
        if case.set == "regression" and card.gate == "block":
            reasons.append("the Forge gate blocks the change")
        if case.set == "improvement":
            allowed = ("pass",) if thresholds.improvement_gate == "pass" else ("pass", "review")
            if card.gate not in allowed:
                reasons.append(f"the Forge gate is {card.gate.upper()}")
            outside = [f for f in changed if case.footprint
                       and not globs.match_any(f, case.footprint)]  # fmt: skip
            if outside:
                reasons.append("changed files outside the original footprint: "
                               + ", ".join(outside[:5]))  # fmt: skip
    result.passed = not reasons
    return result


EFFORT_FILE_MAX_BYTES = 64 * 1024  # the agent's own numbers: a few counters, not a log


def _reported_effort(path: Path) -> dict[str, Any]:
    """The agent's own effort numbers from ``FORGE_EFFORT_FILE``, read without trusting it.

    The agent can write anything at that path, and Forge reads it as itself after the run:
    a link (or a hard link) there would put another file Forge can read into the report.
    So only a plain file the agent wrote is read: no symlink (``O_NOFOLLOW``), no hard
    link, no FIFO or device (``O_NONBLOCK`` so a FIFO can't stall the run), at most
    ``EFFORT_FILE_MAX_BYTES``, and it must hold a JSON object, which is what the report's
    ``reported`` field is. Anything else is noted as an error; no file means no numbers.
    """
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return {}
    except OSError:  # ELOOP for a symlink; anything else Forge can't open is no better
        return {"error": "FORGE_EFFORT_FILE was a link or couldn't be opened, so it wasn't read"}
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return {}  # a folder, FIFO or device: as before, not a file the agent reported in
        if info.st_nlink != 1:
            return {"error": "FORGE_EFFORT_FILE was a hard link, so it wasn't read"}
        data = b""
        while chunk := os.read(fd, EFFORT_FILE_MAX_BYTES + 1 - len(data)):
            data += chunk
            if len(data) > EFFORT_FILE_MAX_BYTES:
                break
    finally:
        os.close(fd)
    if len(data) > EFFORT_FILE_MAX_BYTES:
        return {"error": f"FORGE_EFFORT_FILE was over {EFFORT_FILE_MAX_BYTES} bytes"}
    try:
        reported = json.loads(data.decode("utf-8"))
    except ValueError:  # UnicodeDecodeError is a ValueError too
        return {"error": "FORGE_EFFORT_FILE was not valid JSON"}
    if not isinstance(reported, dict):
        return {"error": "FORGE_EFFORT_FILE was JSON but not an object"}
    return reported


# ── the whole suite ─────────────────────────────────────────────────────────────────


def _median(values: list[float]) -> float:
    return round(statistics.median(values), 1) if values else 0.0


def summarize(cases: list[CaseResult]) -> tuple[dict[str, SetSummary], EffortSummary,
                                                  dict[str, float]]:  # fmt: skip
    """Per-set pass counts, effort totals and medians, and scorecard medians."""
    sets: dict[str, SetSummary] = {
        s: SetSummary(passed=sum(c.passed for c in cases if c.set == s),
                      total=sum(c.set == s for c in cases))
        for s in SETS if any(c.set == s for c in cases)
    }  # fmt: skip
    costs = [c.effort.cost_usd for c in cases]
    priced = all(x is not None for x in costs) and bool(costs)
    total_cost = round(sum(x for x in costs if x is not None), 4) if priced else None
    solved = sum(c.passed for c in cases)
    notes = {c.effort.cost_note for c in cases}
    # A zero total is a real price only when every case was fully priced (a model priced
    # at $0, say a local one); a zero that comes from models with no price stays unknown.
    per_solved = (
        round(total_cost / solved, 4)
        if total_cost is not None and solved and (total_cost > 0 or notes == {"priced"})
        else None
    )
    effort = EffortSummary(
        total_tokens=sum(c.effort.total_tokens for c in cases),
        median_tokens=_median([c.effort.total_tokens for c in cases]),
        total_requests=sum(c.effort.requests for c in cases),
        total_seconds=round(sum(c.effort.seconds for c in cases), 1),
        median_seconds=_median([c.effort.seconds for c in cases]),
        total_cost_usd=total_cost,
        cost_note="priced" if notes == {"priced"} else "; ".join(sorted(notes)),
        pricing_as_of=next(
            (c.effort.pricing_as_of for c in cases if c.effort.pricing_as_of), None
        ),  # fmt: skip
        cost_per_solved_case_usd=per_solved,
    )
    dims = sorted({d for c in cases for d in c.scores})
    medians = {
        d: _median([float(v) for c in cases if (v := c.scores.get(d)) is not None]) for d in dims
    }
    return sets, effort, medians


def verdict(sets: dict[str, SetSummary], isolation: str, thresholds: Thresholds,
            check_network: str | None = None) -> tuple[bool, list[str]]:  # fmt: skip
    """Whether the results qualify the agent, with every reason they don't.

    A set with a bar above zero must have been run: a bar no case measured is not met. A
    run of only some cases (``--case``) can't qualify by leaving out a set it would fail.
    ``check_network`` is the report's: "open" means the hidden checks could reach the
    network. None is a report from before it was recorded, judged as it was then.
    """
    reasons: list[str] = []
    bars = {"regression": thresholds.regression_min, "noop": thresholds.noop_min,
            "improvement": thresholds.improvement_min}  # fmt: skip
    for name, bar in bars.items():
        summary = sets.get(name)
        if not bar or (summary is None and name == "regression"):
            continue  # no bar; a run without regressions gets its own reason below
        if summary is None:
            reasons.append(f"{name}: no cases run, {bar:.0%} required")
        elif summary.rate < bar:
            reasons.append(f"{name}: {summary.passed}/{summary.total} passed, "
                           f"{bar:.0%} required")  # fmt: skip
    if "regression" not in sets:
        reasons.append("the suite has no known-regression cases")
    if thresholds.require_isolation and isolation != "user":
        reasons.append("ran without the sandbox user, so the results can't qualify the agent")
    if thresholds.require_isolation and check_network == "open":
        reasons.append("the hidden checks ran with the network open, so the results can't "
                       "qualify the agent")  # fmt: skip
    return not reasons, reasons


def qualify(
    agent: AgentSpec,
    suite: Suite,
    out: Path,
    sandbox_user: str | None = None,
    pricing: meter.Pricing | None = None,
    thresholds: Thresholds | None = None,
    pass_env: list[str] | None = None,
    only: list[str] | None = None,
    upstreams: dict[str, str] | None = None,
    check_network: netiso.NetworkPolicy | None = None,
) -> Report:
    """Run every case (or ``only`` these ids) and write the sealed report to ``out``.

    ``check_network`` is the hidden checks' network policy (default: none at all; with a
    sandbox user and no way to isolate, the checks aren't run).
    """
    thresholds = thresholds or Thresholds()
    out.mkdir(parents=True, exist_ok=True)
    sandbox = Sandbox(sandbox_user, timeout=suite.limits.seconds)
    judge = Sandbox(sandbox_user, timeout=suite.limits.seconds,
                    network=check_network or JUDGE_NETWORK)  # fmt: skip
    started = datetime.now(UTC).replace(microsecond=0).isoformat()
    results: list[CaseResult] = []
    with tempfile.TemporaryDirectory(prefix="forge-qualify-") as tmp:
        work = Path(tmp)
        work.chmod(0o711)  # the sandbox user can reach its own case, but can't list others
        for case in suite.cases:
            if only and case.id not in only:
                continue
            results.append(run_case(suite, case, agent, sandbox, work, out, pricing,
                                    thresholds, pass_env or [], upstreams, judge))  # fmt: skip
        sandbox.reclaim(work)
    sets, effort, medians = summarize(results)
    judged = judge.record()
    network = judged.tests_network if judged else None
    qualified, reasons = verdict(sets, sandbox.isolation, thresholds, network)
    report = Report(
        agent=agent,
        suite={"name": suite.name, "version": suite.version, "fingerprint": suite.fingerprint},
        isolation=sandbox.isolation,
        check_network=network,
        started=started,
        cases=results,
        sets=sets,
        effort=effort,
        scorecard_medians=medians,
        thresholds=thresholds,
        qualified=qualified,
        reasons=reasons,
    ).seal()
    (out / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    (out / "report.md").write_text(markdown(report), encoding="utf-8")
    return report


def sign(report_path: Path, key: Path) -> Path:
    """Sign the report with an SSH key (ssh-keygen -Y sign); returns the signature file."""
    subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(key), "-n",
                    "forge-qualification", str(report_path)], check=True,
                   capture_output=True)  # fmt: skip
    return report_path.with_name(report_path.name + ".sig")


def verify_signature(report_path: Path, allowed_signers: Path, identity: str) -> bool:
    """Check a report's SSH signature against an allowed-signers file."""
    signature = report_path.with_name(report_path.name + ".sig")
    if not signature.is_file():
        return False
    with report_path.open("rb") as data:
        proc = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(allowed_signers), "-I",
                               identity, "-n", "forge-qualification", "-s", str(signature)],
                              stdin=data, capture_output=True, check=False)  # fmt: skip
    return proc.returncode == 0


# ── report ──────────────────────────────────────────────────────────────────────────


def _usd(value: float | None) -> str:
    return "not priced" if value is None else f"${value:,.4f}"


_PARTIAL = "partial: no price for "


def _cost_basis(effort: EffortSummary) -> str:
    """What the cost was priced at, and the models it leaves out for want of a price.

    ``summarize`` joins the cases' notes with "; ", so a run where some cases called a model
    the pricing file lacks carries "partial: no price for …" next to "priced"; the price
    date alone would hide that the cost undercounts.
    """
    if not effort.pricing_as_of:
        return f" ({effort.cost_note})"
    notes = [n for n in effort.cost_note.split("; ") if n and n != "priced"]
    unpriced = sorted({m for n in notes if n.startswith(_PARTIAL)
                       for m in n.removeprefix(_PARTIAL).split(", ")})  # fmt: skip
    rest = [n for n in notes if not n.startswith(_PARTIAL)]
    parts = [_PARTIAL + ", ".join(unpriced)] if unpriced else []
    return f" ({'; '.join([*parts, *rest, f'prices as of {effort.pricing_as_of}'])})"


def _check_network(report: Report) -> str:
    """The hidden checks' network, for the report's header ("" for an older report)."""
    if report.check_network is None:
        return ""
    return f"hidden checks' network: {report.check_network} · "


def markdown(report: Report) -> str:
    """The report as Markdown, for a registry PR or a review."""
    verdict_line = "✅ QUALIFIED" if report.qualified else "⛔ NOT QUALIFIED"
    agent = report.agent
    lines = [
        f"## Agent qualification · {agent.name} {agent.version} · {verdict_line}",
        "",
        f"Suite `{report.suite['name']}.v{report.suite['version']}` "
        f"(`{str(report.suite['fingerprint'])[:12]}`) · isolation: {report.isolation} · "
        f"{_check_network(report)}started {report.started} · forge {report.forge_version}",
        "",
    ]
    lines += [f"- {r}" for r in report.reasons] + ([""] if report.reasons else [])
    lines += ["| Set | Passed | Rate | Required |", "|---|---|---|---|"]
    bars = {"regression": report.thresholds.regression_min, "noop": report.thresholds.noop_min,
            "improvement": report.thresholds.improvement_min}  # fmt: skip
    for name, s in report.sets.items():
        bar = bars.get(name)
        lines.append(f"| {name} | {s.passed}/{s.total} | {s.rate:.0%} | "
                     f"{'report only' if bar is None else f'{bar:.0%}'} |")  # fmt: skip
    e = report.effort
    lines += [
        "",
        "**Effort** (tokens measured by Forge's proxy): "
        f"{e.total_tokens:,} tokens in {e.total_requests} model calls, "
        f"{e.total_seconds:,.0f} s in total (median {e.median_seconds:,.0f} s per case), "
        f"cost {_usd(e.total_cost_usd)}"
        + (f", {_usd(e.cost_per_solved_case_usd)} per solved case"
           if e.cost_per_solved_case_usd is not None else "")
        + _cost_basis(e),
        "",
        "| Case | Set | Result | Gate | Tokens | Time | Commits | Why |",
        "|---|---|---|---|---|---|---|---|",
    ]  # fmt: skip
    for c in report.cases:
        lines.append(
            f"| `{c.id}` | {c.set} | {'pass' if c.passed else 'FAIL'} | {c.gate or '—'} | "
            f"{c.effort.total_tokens:,} | {c.effort.seconds:,.0f} s | {c.effort.commits} | "
            f"{'; '.join(c.reasons)} |"
        )
    if report.scorecard_medians:
        medians = ", ".join(f"{k} {v:g}" for k, v in report.scorecard_medians.items())
        lines += ["", f"Scorecard medians: {medians}."]
    lines += ["", f"<sub>report fingerprint `{report.fingerprint[:16]}`</sub>"]
    return "\n".join(lines) + "\n"
