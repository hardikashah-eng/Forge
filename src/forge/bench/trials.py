"""Independent grading and paired, task-level statistics for Harbor trials."""

import hashlib
import json
import math
import random
import shutil
import statistics
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from forge import gitutil, scorecard, suite_mine

type Row = dict[str, Any]


def digest(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def judge(
    repo: Path,
    case: suite_mine.Candidate,
    workspace: Path,
    out: Path,
    check: Callable[[str, Path], int],
) -> Row:
    """Keep the candidate diff before installing any hidden tests."""
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "candidate"
        subprocess.run(
            ["git", "clone", "--quiet", "--shared", "--no-checkout", str(repo), str(tree)],
            check=True,
        )
        shutil.copytree(workspace, tree, dirs_exist_ok=True)
        git = gitutil.run_git
        git(tree, "add", "-f", "-A")
        oid = git(tree, "write-tree").strip()
        head = git(
            tree,
            "-c",
            "user.name=Forge",
            "-c",
            "user.email=forge@example.invalid",
            "commit-tree",
            oid,
            "-p",
            case.parent,
            "-m",
            "Candidate",
        ).strip()
        patch = subprocess.check_output(
            ["git", "-C", str(tree), "diff", "--binary", case.parent, head]
        )
        (out / "candidate.patch").write_bytes(patch)
        changed = gitutil.changed_files(tree, case.parent, head)
        changed.extend(gitutil.deleted_files(tree, case.parent, head))
        judge_tree = gitutil.export_tree(tree, head, Path(tmp) / "judge")
        for name in case.tests:
            dest = judge_tree / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(
                subprocess.check_output(["git", "-C", str(repo), "show", f"{case.sha}:{name}"])
            )
        exit_code = check(
            suite_mine.command_for(suite_mine.DEFAULT_COMMAND, case.tests), judge_tree
        )
        card = scorecard.score(tree, case.parent, head, policy_ref=case.parent)
        (out / "scorecard.json").write_text(card.model_dump_json(indent=2))
        outside = sorted(set(changed) - set(case.code))
        return dict(
            base=case.parent,
            patch_sha256=hashlib.sha256(patch).hexdigest(),
            check_exit=exit_code,
            gate=card.gate,
            policy_fingerprint=card.fingerprint,
            outside=outside,
            passed=exit_code == 0,
            approved=bool(changed and exit_code == 0 and card.gate == "pass" and not outside),
        )


def report(rows: list[Row], agents: list[str], tasks: list[str]) -> Row:
    if not tasks or not agents:
        raise ValueError("empty comparison")
    seen = set()
    for r in rows:
        if r["trial_id"] in seen:
            raise ValueError("duplicate trial ID")
        seen.add(r["trial_id"])
    summaries: Row = {}
    values: dict[str, list[float]] = {}
    for agent in agents:
        group = [r for r in rows if r["agent"] == agent]
        first = [r for r in group if r["attempt"] == 1]
        spent = [r.get("cost_usd") for r in group]
        known = all(isinstance(x, (int, float)) and math.isfinite(x) and x >= 0 for x in spent)
        total = sum(float(x) for x in spent if x is not None) if known else None
        approved = {r["task"] for r in group if r.get("approved")}
        values[agent] = [
            statistics.mean(int(r.get("approved", False)) for r in group if r["task"] == t)
            for t in tasks
        ]
        summaries[agent] = {
            "Pass@1": sum(r.get("passed", False) for r in first) / len(tasks),
            "Mergeable@1": sum(r.get("approved", False) for r in first) / len(tasks),
            "cost_usd": total,
            "cost_per_approved": total / len(approved) if approved and total is not None else None,
            "reviews": sum(r.get("gate") == "review" for r in group),
            "incomplete": sum("error" in r for r in group),
            "unstable_tasks": [t for t, v in zip(tasks, values[agent], strict=True) if 0 < v < 1],
        }
    for agent in agents[1:]:
        differences = [x - y for x, y in zip(values[agent], values[agents[0]], strict=True)]
        rng = random.Random(0)  # noqa: S311 - reproducible paired bootstrap
        means = sorted(statistics.mean(rng.choices(differences, k=len(tasks))) for _ in range(1000))
        summaries[agent]["paired_delta_vs_first"] = [
            statistics.mean(differences),
            means[25],
            means[974],
        ]
    return {"agents": summaries, "trials": rows, "advisory": True}


def markdown(result: Row) -> str:
    lines = [
        "# Repository benchmark",
        "",
        f"{result['available']} eligible tasks of {result['requested']} requested. "
        f"{result['attempts']} planned attempts. Advisory only.",
        "",
        "| Agent | Pass@1 | Mergeable@1 | USD / approved task | Reviews | Incomplete |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, m in result["agents"].items():
        value = m["cost_per_approved"]
        cost = f"{value:.4f}" if value is not None else "—"
        lines.append(
            f"| {name} | {m['Pass@1']:.1%} | {m['Mergeable@1']:.1%} | "
            f"{cost} | {m['reviews']} | {m['incomplete']} |"
        )
    lines.extend(
        [
            "",
            "The oracle receives the reference fix. Nop makes no change. "
            "Exclude both controls from agent selection.",
            "See report.json for paired bootstrap intervals, unstable tasks and trial IDs.",
        ]
    )
    return "\n".join(lines) + "\n"
