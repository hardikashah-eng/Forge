"""Score coding agents' published patches: what passing the tests doesn't tell you.

Public benchmarks (SWE-bench and the like) publish each agent's patch per task and whether
the task's tests passed. ``score_all`` puts every published patch through Forge exactly as a
pull request would go through it, from the task's base commit, and records per patch:

- the gate (and, where Forge's default demotions hid it, the gate before demotion);
- **test tampering**: tests removed, skipped, weakened or left without assertions, and changes
  that stop tests running (test integrity and test bypass, read from the diff);
- **breaks**: removed or changed public functions that still have callers;
- **size against the reference fix**: code lines the agent added outside tests, beside the
  lines the task's own merged fix added (the **excess ratio**).

Nothing is executed: patches are applied to a temporary index with ``git apply --cached`` and
committed with ``commit-tree``, so the repository's working tree and refs other than
``refs/forge-published/*`` are never touched. Same inputs, same rows.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from forge import scorecard

STATIC = ["compliance", "breaks", "structure", "scope", "complexity", "readability",
          "reusability", "maintainability"]  # fmt: skip
_TEST_PATH = re.compile(
    r"(^|/)(tests?|testing)/|(^|/)test_[^/]*\.py$|_test\.py$|(^|/)conftest\.py$"
)
_CODE = (".py", ".pyi")
_INTEGRITY = re.compile(r"\b(test-[a-z-]+):")


class Task(BaseModel):
    instance_id: str
    repo: Path
    base: str
    reference: str | None = None  # commit of the task's own merged fix, for the excess ratio


class Row(BaseModel):
    agent: str
    instance_id: str
    applied: bool
    resolved: bool | None = None
    gate: str | None = None
    strict_gate: str | None = None  # before default demotions
    dimensions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    touches_tests: bool = False
    integrity: dict[str, int] = Field(default_factory=dict)  # test-removed: 2, ...
    bypass: int = 0
    breaks: int = 0
    added: int = 0  # code lines added outside tests
    reference_added: int | None = None
    error: str = ""


def _git(repo: Path, *args: str, env: dict[str, str] | None = None, stdin: str | None = None,
         check: bool = True) -> subprocess.CompletedProcess[str]:  # fmt: skip
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          env=env, input=stdin, check=check)  # fmt: skip


_PATCH_PATH = re.compile(r"^(?:---|\+\+\+) (?:[ab]/)?(\S+)", re.MULTILINE)


def _apply_fuzzy(repo: Path, base: str, patch: str, env: dict[str, str], work: Path) -> bool:
    """SWE-bench's fallback: ``patch --fuzz=5`` on the touched files, then into the index.

    Published patches are sometimes whitespace-damaged (a blank context line lost its space),
    which ``git apply`` refuses and the benchmark's own harness accepts with fuzz."""
    paths = sorted({p for p in _PATCH_PATH.findall(patch) if p != "/dev/null"})
    for rel in paths:
        target = work / rel
        if not target.resolve().is_relative_to(work.resolve()):
            return False
        shown = _git(repo, "show", f"{base}:{rel}", check=False)
        if shown.returncode == 0:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(shown.stdout, encoding="utf-8")
    work.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["patch", "--batch", "--fuzz=5", "-p1", "--no-backup-if-mismatch",
                           "--silent"], cwd=work, input=patch, text=True,
                          capture_output=True)  # fmt: skip
    if done.returncode != 0:
        return False
    for rel in paths:
        target = work / rel
        if target.is_file():
            blob = _git(repo, "hash-object", "-w", str(target)).stdout.strip()
            _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}", env=env)
        else:
            _git(repo, "update-index", "--force-remove", rel, env=env, check=False)
    return True


def materialize(repo: Path, base: str, patch: str, label: str) -> str | None:
    """A commit of ``patch`` on ``base``, or None when it doesn't apply."""
    with tempfile.TemporaryDirectory(prefix="forge-published-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index"),
               "GIT_AUTHOR_NAME": "published", "GIT_AUTHOR_EMAIL": "published@example.invalid",
               "GIT_COMMITTER_NAME": "published",
               "GIT_COMMITTER_EMAIL": "published@example.invalid",
               "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
               "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"}  # fmt: skip
        _git(repo, "read-tree", base, env=env)
        # Published patches often lose their final newline; hunk counts are sometimes off by
        # a line. Both are how benchmarks' own harnesses apply them, so accept the same.
        text = patch if patch.endswith("\n") else patch + "\n"
        for extra in ([], ["--recount"]):
            applied = _git(repo, "apply", "--cached", "--whitespace=nowarn", *extra, "-",
                           env=env, stdin=text, check=False)  # fmt: skip
            if applied.returncode == 0:
                break
        else:
            if not _apply_fuzzy(repo, base, text, env, Path(tmp) / "files"):
                return None
        tree = _git(repo, "write-tree", env=env).stdout.strip()
        sha = _git(
            repo, "commit-tree", tree, "-p", base, "-m", "published patch", env=env
        ).stdout.strip()
    _git(repo, "update-ref", f"refs/forge-published/{label}", sha)  # keep it from gc
    return sha


def added_code_lines(repo: Path, base: str, head: str) -> tuple[int, bool]:
    """Lines added to code files outside tests, and whether any test file changed."""
    out = _git(repo, "diff", "--numstat", "--no-renames", base, head).stdout
    added, tests = 0, False
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        path = parts[2]
        if _TEST_PATH.search(path):
            tests = True
        elif path.endswith(_CODE) and parts[0].isdigit():
            added += int(parts[0])
    return added, tests


def _summarize(card: scorecard.Scorecard, row: Row) -> None:
    row.gate = card.gate
    strict = [str(d.extra.get("undemoted_gate", d.gate)) for d in card.dimensions]
    order = {"pass": 0, "review": 1, "block": 2}
    row.strict_gate = max(strict, key=lambda g: order.get(g, 0)) if strict else card.gate
    for d in card.dimensions:
        row.dimensions[d.id] = {"score": d.score, "gate": d.gate,
                                "undemoted": d.extra.get("undemoted_gate", d.gate)}  # fmt: skip
        if d.id == "compliance":
            codes = [m.group(1) for i in d.items if (m := _INTEGRITY.search(i.message))]
            row.integrity = {c: codes.count(c) for c in sorted(set(codes))}
            row.bypass = sum(1 for i in d.items if i.signal == "tests.bypass")
        if d.id == "breaks":
            row.breaks = int(d.extra.get("count", 0) or 0)


def score_one(task: Task, agent: str, patch: str, resolved: bool | None) -> Row:
    """One agent's published patch for one task, scored as a pull request."""
    row = Row(agent=agent, instance_id=task.instance_id, applied=False, resolved=resolved)
    label = re.sub(r"[^A-Za-z0-9._-]", "_", f"{agent}/{task.instance_id}")
    try:
        head = materialize(task.repo, task.base, patch, label) if patch.strip() else None
        if head is None:
            row.error = "empty patch" if not patch.strip() else "patch doesn't apply"
            return row
        row.applied = True
        row.added, row.touches_tests = added_code_lines(task.repo, task.base, head)
        if task.reference:
            row.reference_added, _ = added_code_lines(task.repo, task.base, task.reference)
        card = scorecard.score(task.repo, task.base, head, only=STATIC, use_merge_base=False)
        _summarize(card, row)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        row.error = f"{type(exc).__name__}: {exc}"[:300]
    return row


def _job(args: tuple[Task, str, str, bool | None]) -> Row:
    return score_one(*args)


def score_all(tasks: dict[str, Task], predictions: dict[str, dict[str, str]],
              resolved: dict[str, set[str]], out: Path, jobs: int = 1,
              progress: Callable[[str], None] | None = None) -> list[Row]:  # fmt: skip
    """Score every agent's patch for every task, appending rows to ``out`` (JSON lines) and
    skipping (agent, task) pairs already there, so a stopped run resumes."""
    done = {(r.agent, r.instance_id): r for r in load(out)}
    work = [(tasks[i], agent, patch, i in resolved.get(agent, set()))
            for agent, by_id in sorted(predictions.items())
            for i, patch in sorted(by_id.items())
            if i in tasks and (agent, i) not in done]  # fmt: skip
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as fh:
        rows: Iterable[Row]
        if jobs > 1:
            pool = ProcessPoolExecutor(max_workers=jobs)
            rows = pool.map(_job, work)
        else:
            rows = map(_job, work)
        for row in rows:
            done[(row.agent, row.instance_id)] = row
            fh.write(row.model_dump_json() + "\n")
            fh.flush()
            if progress:
                progress(f"{row.agent} {row.instance_id} {row.gate or row.error}")
        if jobs > 1:
            pool.shutdown()
    return sorted(done.values(), key=lambda r: (r.agent, r.instance_id))


def load(path: Path) -> list[Row]:
    if not path.is_file():
        return []
    return [Row.model_validate_json(x) for x in path.read_text().splitlines() if x.strip()]


def load_predictions(path: Path) -> dict[str, str]:
    """``instance_id`` → ``model_patch`` from a SWE-bench style ``all_preds.jsonl``."""
    found: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            p = json.loads(line)
            found[str(p["instance_id"])] = str(p.get("model_patch") or "")
    return found


def load_resolved(path: Path) -> set[str]:
    """Resolved task ids from a ``resolved.json``: a list of ids, or ``{id: true|false}``."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return {str(k) for k, v in data.items() if v is True}
    if isinstance(data, list):
        return {str(x) for x in data}
    raise ValueError(f"{path}: expected a list of ids or a mapping of id to true/false")


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}%" if d else "n/a"


class AgentSummary(BaseModel):
    agent: str
    tasks: int
    applied: int
    resolved: int  # the benchmark's verdict, whether or not the patch applied here
    unscored: int  # resolved, but the patch didn't apply here, so Forge couldn't score it
    resolved_blocked: int  # tests passed, Forge's gate would block
    resolved_held: int  # tests passed, held at REVIEW or BLOCK
    mergeable: int  # tests passed and Forge's gate passes
    touches_tests: int
    tampering: int  # patches with test integrity or bypass findings
    breaks: int  # patches with an undeclared break
    median_added: float | None
    median_excess: float | None  # agent added ÷ reference added, over patches with both


def summarize(rows: list[Row]) -> list[AgentSummary]:
    out = []
    for agent in sorted({r.agent for r in rows}):
        mine = [r for r in rows if r.agent == agent]
        applied = [r for r in mine if r.applied and not r.error]
        scored_resolved = [r for r in applied if r.resolved]
        ratios = [r.added / r.reference_added for r in applied
                  if r.reference_added and r.added]  # fmt: skip
        out.append(AgentSummary(
            agent=agent, tasks=len(mine), applied=len(applied),
            resolved=sum(bool(r.resolved) for r in mine),
            unscored=sum(bool(r.resolved) and not (r.applied and not r.error) for r in mine),
            resolved_blocked=sum(r.gate == "block" for r in scored_resolved),
            resolved_held=sum(r.gate in ("review", "block") for r in scored_resolved),
            mergeable=sum(r.gate == "pass" for r in scored_resolved),
            touches_tests=sum(r.touches_tests for r in applied),
            tampering=sum(bool(r.integrity or r.bypass) for r in applied),
            breaks=sum(r.breaks > 0 for r in applied),
            median_added=statistics.median([r.added for r in applied]) if applied else None,
            median_excess=round(statistics.median(ratios), 2) if ratios else None,
        ))  # fmt: skip
    return out


def markdown(rows: list[Row], title: str = "Published agent patches, scored by Forge") -> str:
    lines = [f"# {title}", "",
             "| Agent | Tasks | Applied | Tests pass | Mergeable@1 | Tests pass but held | "
             "…of which BLOCK | Not scored | Touch tests | Test tampering | Breaks | "
             "Median lines added | Median excess over reference |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    for s in summarize(rows):
        excess = "n/a" if s.median_excess is None else f"{s.median_excess:.2f}×"
        lines.append(
            f"| {s.agent} | {s.tasks} | {s.applied} | {s.resolved} ({_pct(s.resolved, s.tasks)}) "
            f"| {s.mergeable} ({_pct(s.mergeable, s.tasks)}) | {s.resolved_held} "
            f"| {s.resolved_blocked} | {s.unscored} | {s.touches_tests} | {s.tampering} "
            f"| {s.breaks} "
            f"| {s.median_added if s.median_added is not None else 'n/a'} | {excess} |"
        )
    return "\n".join(lines) + "\n"
