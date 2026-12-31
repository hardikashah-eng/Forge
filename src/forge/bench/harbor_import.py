"""Import a finished Harbor job and re-judge every trial (design slice 4).

Harbor already ran the agents. Forge reads the recorded job read-only, rebuilds each
trial's patch in a clean checkout of the task's base commit, runs the hidden tests in
its own sandbox and scores the patch with the base commit's policy. Harbor's verifier
result is kept as *reported* and never decides anything.

A trial that recorded no complete workspace (an exception, a missing or linked
artifact) is **incomplete**: never a pass and never a failure. So is a task an agent
has no trial for, so the denominator stays every eligible task.
"""

import json
import tomllib
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from forge import gitutil, suite_mine
from forge.bench import dataset, trials
from forge.execution import harbor

Row = trials.Row
ISOLATION = "unknown: recorded by Harbor, not by Forge"


def task_names(source: Path) -> dict[str, str]:
    """Map each Repo2Bench task directory name to the commit it reproduces."""
    names = {}
    for metadata in sorted(source.glob("*/task.toml")):
        names[metadata.parent.name] = tomllib.loads(metadata.read_text())["metadata"]["commit_sha"]
    return names


def label(raw: dict[str, Any]) -> str:
    """The agent as Forge names it: ``name`` or ``name=provider/model``."""
    info = raw.get("agent_info") or {}
    name = info.get("name")
    if not isinstance(name, str) or not name or "," in name or "=" in name:
        raise ValueError(f"Harbor trial {raw.get('id')} names no usable agent")
    model = info.get("model_info") or {}
    if isinstance(model, dict) and model.get("name"):
        provider = model.get("provider")
        return f"{name}={provider}/{model['name']}" if provider else f"{name}={model['name']}"
    return name


def read_job(job: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Every trial in a Harbor job directory, in a fixed order. Duplicates are refused."""
    if job.is_symlink() or not job.is_dir():
        raise ValueError(f"expected a Harbor job directory: {job}")
    found = []
    seen: set[str] = set()
    for result in sorted(job.glob("*/result.json")):
        if result.is_symlink() or result.parent.is_symlink():
            raise ValueError(f"linked Harbor trial: {result.parent.name}")
        raw = json.loads(result.read_text())
        trial_id = raw.get("id")
        if not isinstance(trial_id, str) or not trial_id:
            raise ValueError(f"unidentified Harbor trial: {result.parent.name}")
        if trial_id in seen:
            raise ValueError(f"duplicate Harbor trial ID: {trial_id}")
        seen.add(trial_id)
        found.append((result.parent, raw))
    if not found:
        raise ValueError(f"no trials (*/result.json) in {job}")
    return found


def _reported(raw: dict[str, Any]) -> Row:
    usage = raw.get("agent_result") or {}
    verifier = raw.get("verifier_result") or {}
    return {
        "n_input_tokens": usage.get("n_input_tokens"),
        "n_output_tokens": usage.get("n_output_tokens"),
        "n_cache_tokens": usage.get("n_cache_tokens"),
        "cost_usd": usage.get("cost_usd"),
        "verifier": verifier.get("rewards", verifier.get("reward")),
    }


def import_job(
    repo: Path,
    job: Path,
    source: Path,
    out: Path,
    check: Callable[[str, Path], int],
    agents: list[str] | None = None,
) -> Row:
    """Re-judge a recorded Harbor job against the Repo2Bench tasks it ran."""
    repo = repo.resolve()
    head = gitutil.resolve(repo, "HEAD")
    names = task_names(source)
    recorded = read_job(job)
    mined = dataset.discover(repo, head, max(1, len(names)), check, source)
    cases = {case.sha: case for case in mined.cases}
    rejected = {item.sha: item.reason for item in mined.rejected}
    out.mkdir(mode=0o700, parents=True)
    (out / "dataset.json").write_text(
        json.dumps(dict(head=head, job=job.name, history=mined.model_dump()), indent=2)
    )

    excluded: list[Row] = []
    pending: dict[tuple[str, str], list[tuple[Path, dict[str, Any]]]] = {}
    for trial, raw in recorded:
        task_name = raw.get("task_name") or ""
        sha = names.get(task_name, "")
        reason = None
        if sha not in cases:
            reason = f"task excluded: {rejected[sha]}" if sha in rejected else "task not in dataset"
        if reason:
            excluded.append(dict(harbor_id=raw["id"], task_name=task_name, reason=reason))
            continue
        pending.setdefault((label(raw), sha), []).append((trial, raw))

    seen_agents = sorted({agent for agent, _ in pending})
    if agents is None:
        agents = seen_agents
    elif sorted(agents) != seen_agents:
        raise ValueError(f"--agents must name the job's agents: {','.join(seen_agents)}")
    if not agents:
        raise ValueError("no trial in the job ran an eligible task")

    rows: list[Row] = []
    for case in mined.cases:
        for agent in agents:
            attempts = sorted(
                pending.get((agent, case.sha), []),
                key=lambda item: (str(item[1].get("started_at") or ""), item[1]["id"]),
            )
            if not attempts:
                tid = trials.digest(["harbor-import", "missing", agent, case.sha])
                row = dict(trial_id=tid, agent=agent, task=case.sha, attempt=1)
                row["error"] = "incomplete: the job has no trial of this task for this agent"
                folder = out / tid
                folder.mkdir()
                (folder / "trial.json").write_text(json.dumps(row, indent=2))
                rows.append(row)
                continue
            for attempt, (trial, raw) in enumerate(attempts, start=1):
                rows.append(_judge(repo, cases[case.sha], trial, raw, agent, attempt, out, check))

    result: Row = dict(
        requested=len(names),
        available=len(mined.cases),
        attempts=len(rows),
        agents=agents,
        source="harbor-import",
        scanned=mined.scanned,
        excluded=len(mined.rejected),
        excluded_trials=excluded,
        out=str(out),
    )
    result.update(trials.report(rows, agents, [c.sha for c in mined.cases]))
    (out / "report.json").write_text(json.dumps(result, indent=2, allow_nan=False))
    (out / "report.md").write_text(markdown(result))
    return result


def _judge(
    repo: Path,
    case: suite_mine.Candidate,
    trial: Path,
    raw: dict[str, Any],
    agent: str,
    attempt: int,
    out: Path,
    check: Callable[[str, Path], int],
) -> Row:
    tid = trials.digest(["harbor-import", raw["id"]])
    folder = out / tid
    folder.mkdir()
    row: Row = dict(trial_id=tid, agent=agent, task=case.sha, attempt=attempt)
    reported = _reported(raw)
    row.update(
        harbor_id=raw["id"],
        harbor_trial=trial.name,
        reported=reported,
        seconds=harbor.duration(raw),
        agent_info=raw.get("agent_info"),
        cost_usd=reported["cost_usd"],
        isolation=ISOLATION,
    )
    try:
        workspace, _ = harbor.collect(trial)
        row.update(trials.judge(repo, case, workspace, folder, check))
    except (ValueError, OSError, KeyError, gitutil.GitError) as exc:
        row["error"] = f"incomplete: {exc}"
    (folder / "trial.json").write_text(json.dumps(row, indent=2, allow_nan=False))
    return row


def markdown(result: Row) -> str:
    text = trials.markdown(result)
    lines = [
        "",
        "Imported from a recorded Harbor job and re-judged by Forge: the verifier's reward "
        "is kept in each trial as reported and decides nothing. Isolation was not recorded "
        "by Forge, so these results can't qualify an agent on their own.",
    ]
    if result["excluded_trials"]:
        lines += ["", "| Harbor trial | Task | Excluded because |", "|---|---|---|"]
        for item in result["excluded_trials"]:
            name = str(item["task_name"]).replace("|", "\\|")
            lines.append(f"| {item['harbor_id']} | {name} | {item['reason']} |")
    return text + "\n".join(lines) + "\n"


def from_args(args: Any) -> Row:
    """``forge bench import --format harbor JOB --dataset TASKS --repo REPO --out NEW``."""
    if args.dataset is None:
        raise ValueError("--format harbor needs --dataset: the Repo2Bench tasks the job ran")
    if args.out is None or args.resume:
        raise ValueError("--format harbor needs a new --out directory (no --resume)")
    image_id = harbor.preflight(args.image, False)
    agents = args.agents.split(",") if args.agents else None
    return import_job(
        (args.repo or Path.cwd()),
        args.source,
        args.dataset,
        args.out.resolve(),
        partial(harbor.test_tree, image_id),
        agents,
    )
