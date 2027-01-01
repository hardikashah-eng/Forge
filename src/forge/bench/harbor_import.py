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


def _trial_id(result: Path) -> tuple[str, dict[str, Any]]:
    if result.is_symlink() or result.parent.is_symlink():
        raise ValueError(f"linked Harbor trial: {result.parent.name}")
    raw = json.loads(result.read_text())
    trial_id = raw.get("id")
    if not isinstance(trial_id, str) or not trial_id:
        raise ValueError(f"unidentified Harbor trial: {result.parent.name}")
    return trial_id, raw


def read_job(job: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Every trial in a Harbor job directory, in a fixed order. Duplicates are refused."""
    if job.is_symlink() or not job.is_dir():
        raise ValueError(f"expected a Harbor job directory: {job}")
    found: dict[str, tuple[Path, dict[str, Any]]] = {}
    for result in sorted(job.glob("*/result.json")):
        trial_id, raw = _trial_id(result)
        if trial_id in found:
            raise ValueError(f"duplicate Harbor trial ID: {trial_id}")
        found[trial_id] = (result.parent, raw)
    if not found:
        raise ValueError(f"no trials (*/result.json) in {job}")
    return list(found.values())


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


type Recorded = list[tuple[Path, dict[str, Any]]]


def _group(
    recorded: Recorded, names: dict[str, str], mined: suite_mine.Mined
) -> tuple[dict[tuple[str, str], Recorded], list[Row]]:
    """Trials by (agent, task), and the trials of tasks that aren't eligible."""
    eligible = {case.sha for case in mined.cases}
    rejected = {item.sha: f"task excluded: {item.reason}" for item in mined.rejected}
    pending: dict[tuple[str, str], Recorded] = {}
    excluded: list[Row] = []
    for trial, raw in recorded:
        task_name = raw.get("task_name") or ""
        sha = names.get(task_name, "")
        if sha in eligible:
            pending.setdefault((label(raw), sha), []).append((trial, raw))
        else:
            reason = rejected.get(sha, "task not in dataset")
            excluded.append(dict(harbor_id=raw["id"], task_name=task_name, reason=reason))
    return pending, excluded


def _agents(pending: dict[tuple[str, str], Recorded], agents: list[str] | None) -> list[str]:
    seen = sorted({agent for agent, _ in pending})
    if not seen:
        raise ValueError("no trial in the job ran an eligible task")
    if agents is not None and sorted(agents) != seen:
        raise ValueError(f"--agents must name the job's agents: {','.join(seen)}")
    return agents or seen


def _missing(agent: str, task: str, out: Path) -> Row:
    tid = trials.digest(["harbor-import", "missing", agent, task])
    row = dict(trial_id=tid, agent=agent, task=task, attempt=1)
    row["error"] = "incomplete: the job has no trial of this task for this agent"
    (out / tid).mkdir()
    (out / tid / "trial.json").write_text(json.dumps(row, indent=2))
    return row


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
    pending, excluded = _group(recorded, names, mined)
    agents = _agents(pending, agents)
    out.mkdir(mode=0o700, parents=True)
    (out / "dataset.json").write_text(
        json.dumps(dict(head=head, job=job.name, history=mined.model_dump()), indent=2)
    )
    rows: list[Row] = []
    for case in mined.cases:
        for agent in agents:
            attempts = sorted(
                pending.get((agent, case.sha), []),
                key=lambda item: (str(item[1].get("started_at") or ""), item[1]["id"]),
            )
            rows.extend(
                _judge(repo, case, trial, raw, agent, attempt, out, check)
                for attempt, (trial, raw) in enumerate(attempts, start=1)
            )
            if not attempts:
                rows.append(_missing(agent, case.sha, out))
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
