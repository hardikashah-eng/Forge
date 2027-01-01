"""Repository benchmarks. Existing registry comparisons retain their original syntax."""

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from functools import partial
from pathlib import Path
from typing import Any

from forge import gitutil, suite, suite_mine
from forge.bench import dataset, settings, trials
from forge.execution import harbor

ERRORS = (ValueError, OSError, subprocess.SubprocessError, KeyError, gitutil.GitError)


def options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--agents", help="Comma-separated Harbor agents, optionally agent=model")
    p.add_argument("--repo", type=Path)
    p.add_argument("--dataset", type=Path, help="Repo2Bench tasks matching this repository")
    p.add_argument("--out", type=Path, help="New directory, or previous run with --resume")
    p.add_argument("--limit", type=int)
    p.add_argument("--trials", type=int)
    p.add_argument("--budget", type=float, default=0.0)
    p.add_argument("--provider-cap", type=float, help="Externally enforced USD limit per trial")
    p.add_argument("--reviewed-prompts", type=Path, help="Reviewed task SHA to prompt SHA256 map")
    p.add_argument("--allow-provider", action="store_true", help="Permit provider API traffic")
    p.add_argument(
        "--claude-auth",
        choices=["api-key", "plan"],
        default="api-key",
        help="plan: run claude-code on your Claude plan with CLAUDE_CODE_OAUTH_TOKEN",
    )
    p.add_argument("--plan-runs", type=int, help="Most plan trials this output may start")
    p.add_argument("--plan-tokens", type=int, help="Stop starting plan trials past these tokens")
    p.add_argument("--image", default=harbor.IMAGE, help="Local pytest image with worker UID 10001")
    p.add_argument("--resume", action="store_true")


def add_parsers(sub: Any) -> None:
    verbs = sub.add_parser("bench", help="Prepare and run repository benchmarks").add_subparsers(
        dest="operation", required=True
    )
    for op in ("coverage", "plan", "prepare", "import", "run", "rejudge"):
        p = verbs.add_parser(op)
        options(p)
        if op == "import":
            p.add_argument("--format", choices=["repo2bench"], default="repo2bench")
            p.add_argument("source", type=Path)


def auth_for(args: argparse.Namespace, agent: str) -> str:
    """Only claude-code can run on a Claude plan sign-in; every other agent uses its key."""
    auth = getattr(args, "claude_auth", None) or "api-key"
    return auth if agent == "claude-code" else "api-key"


def plan(args: argparse.Namespace, count: int) -> trials.Row:
    if args.limit is None or args.trials is None:
        args = settings.configure(args)
    if args.limit < 1 or args.trials < 1 or count < 0:
        raise ValueError("limit and trials must be positive")
    agents = (args.agents or "nop").split(",")
    if len(set(agents)) != len(agents):
        raise ValueError("duplicate agent")
    paid = on_plan = 0
    for label in agents:
        name, _, model = label.partition("=")
        if label in ("oracle", "nop"):
            continue
        if name not in harbor.PROVIDERS or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:/+-]*", model
        ):
            raise ValueError("use nop, oracle or codex=MODEL,claude-code=MODEL,gemini-cli=MODEL")
        if auth_for(args, name) == "plan":
            on_plan += 1
        else:
            paid += 1
    cap = args.provider_cap or 0.0
    if not all(math.isfinite(v) and v >= 0 for v in (cap, args.budget)) or (paid and not cap):
        raise ValueError("paid agents need a positive externally enforced --provider-cap")
    cost = count * args.trials * paid * cap
    extra: trials.Row = {}
    if on_plan:
        # A plan run sends no bill, so it is capped by trials started instead of dollars.
        runs = count * args.trials * on_plan
        limit = getattr(args, "plan_runs", None)
        tokens = getattr(args, "plan_tokens", None)
        if not limit or limit < 1 or (tokens is not None and tokens < 1):
            raise ValueError("plan sign-in runs need a positive --plan-runs")
        # The cap itself stays out of this proposal, which fixes the run's identity, so a
        # later --resume may raise it.
        extra = dict(auth="plan", plan_runs=runs)
    return dict(
        requested=args.limit,
        available=count,
        agents=agents,
        attempts=count * len(agents) * args.trials,
        max_usd=cost,
        budget=args.budget,
        within_budget=cost <= args.budget,
        **extra,
    )


def save(path: Path, row: trials.Row) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(row, indent=2, allow_nan=False))
    tmp.replace(path)


def billed(agent: str, auth: str, usage: trials.Row) -> Any:
    """Dollars the trial was billed. A plan run's dollars are Harbor's estimate, not a bill."""
    if agent not in harbor.PROVIDERS:
        return 0
    return None if auth == "plan" else usage.get("cost_usd")


def plan_stop(args: argparse.Namespace, ledger: trials.Row, rows: list[trials.Row]) -> str | None:
    """Why no further plan trial may start now, or None."""
    if ledger["started"] >= args.plan_runs:
        return f"--plan-runs {args.plan_runs} trials already started"
    cap = getattr(args, "plan_tokens", None)
    used = sum(trials.tokens(r) for r in rows if r.get("auth") == "plan")
    if cap is not None and used >= cap:
        return f"--plan-tokens {cap} reached ({used} used)"
    return None


def compare(args: argparse.Namespace) -> trials.Row:
    args = settings.configure(args)
    repo = (args.repo or Path.cwd()).resolve()
    head = gitutil.resolve(repo, "HEAD")
    op = getattr(args, "operation", "run")
    source = getattr(args, "source", None) or args.dataset
    running = op in ("run", "rejudge")
    if args.resume and not args.out:
        raise ValueError("resume requires --out")
    if op == "rejudge" and not args.resume:
        raise ValueError("rejudge requires --resume and the original options")
    if op == "run" and not args.agents:
        raise ValueError("specify --agents (try nop,oracle)")
    proposal = plan(args, args.limit)
    for label in proposal["agents"]:
        agent = label.partition("=")[0]
        if op == "run" and agent in harbor.PROVIDERS:
            key = harbor.credential(agent, auth_for(args, agent))
            if not args.allow_provider or not os.environ.get(key):
                raise ValueError(f"provider execution requires --allow-provider and {key}")
    image_id = harbor.preflight(args.image, op == "run")
    check = partial(harbor.test_tree, image_id)
    out = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix="forge-bench-"))
    if args.out and not args.resume:
        out.mkdir(mode=0o700, parents=True)
    index = out / "dataset.json"
    if args.resume:
        saved = json.loads(index.read_text())
        mined = suite_mine.Mined.model_validate(saved["history"])
        if saved["head"] != head or saved["image"] != image_id:
            raise ValueError("repository or image changed, start a fresh benchmark")
    else:
        mined = dataset.discover(repo, head, args.limit, check, source)
        save(index, dict(head=head, image=image_id, history=mined.model_dump()))
    prompt_audits = {case.sha: dataset.prompt_audit(repo, case) for case in mined.cases}
    if any(audit["status"] == "requires-review" for audit in prompt_audits.values()):
        raise ValueError("prompt may reveal reference or hidden test; prepare a fresh suite")
    save(out / "prompt-audit.json", prompt_audits)
    result = plan(args, len(mined.cases))
    result.update(out=str(out), scanned=mined.scanned, excluded=len(mined.rejected))
    result["coverage"] = dataset.coverage(repo, head, mined)
    save(out / "coverage.json", result["coverage"])
    if not mined.cases and op == "coverage":
        return result
    if not mined.cases:
        raise ValueError(f"no eligible tasks, see {index}")
    if not args.resume:
        directory = suite_mine.write(
            repo, head, mined, out, "benchmark", 1, suite_mine.DEFAULT_COMMAND
        )
        save(
            out / "lock.json",
            {
                "fingerprint": suite.load(directory).fingerprint,
                "dataset": trials.digest(json.loads(index.read_text())),
            },
        )
    lock = json.loads((out / "lock.json").read_text())
    if lock["fingerprint"] != suite.load(out / "benchmark.v1").fingerprint or (
        lock["dataset"] != trials.digest(json.loads(index.read_text()))
    ):
        raise ValueError("suite or dataset changed")
    if not running:
        return result
    if op == "run" and any(
        label.partition("=")[0] in harbor.PROVIDERS for label in result["agents"]
    ):
        dataset.require_reviewed_prompts(getattr(args, "reviewed_prompts", None), prompt_audits)
    if not result["within_budget"]:
        raise ValueError(f"planned cost exceeds budget: {result}")
    if result.get("plan_runs", 0) > (getattr(args, "plan_runs", None) or 0):
        raise ValueError(f"planned plan trials exceed --plan-runs: {result['plan_runs']}")
    identity = trials.digest([lock, image_id, proposal, args.trials, args.provider_cap])
    config = out / "run.json"
    if config.exists() and json.loads(config.read_text())["id"] != identity:
        raise ValueError("configuration changed, requalification requires a new output")
    save(config, {"id": identity, "plan": result})
    ledger_path = out / "plan-ledger.json"
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else {"started": 0}
    halted: str | None = None
    rows = []
    for case in mined.cases:
        for label in result["agents"]:
            for repeat in range(1, args.trials + 1):
                tid = trials.digest([identity, case.sha, label, repeat])
                folder = out / tid
                record = folder / "trial.json"
                if record.exists() and op != "rejudge":
                    row = json.loads(record.read_text())
                    if row["trial_id"] != tid:
                        raise ValueError("trial ID mismatch")
                    if "error" not in row and "paused" not in row:
                        rows.append(row)
                        continue
                folder.mkdir(exist_ok=True)
                row = dict(trial_id=tid, agent=label, task=case.sha, attempt=repeat)
                agent, _, model = label.partition("=")
                auth = auth_for(args, agent) if agent in harbor.PROVIDERS else "api-key"
                try:
                    existing = list((folder / "job").glob("*/result.json"))
                    if len(existing) == 1:
                        trial = existing[0].parent
                    elif op == "rejudge" or (folder / "started").exists():
                        raise ValueError("unresolved trial, refusing automatic rebilling")
                    elif auth == "plan" and (reason := halted or plan_stop(args, ledger, rows)):
                        row["paused"] = reason
                        save(record, row)
                        rows.append(row)
                        continue
                    else:
                        task = folder / "task"
                        harbor.task(repo, case, task, agent, args.image)
                        (folder / "started").touch(exist_ok=False)
                        if auth == "plan":
                            ledger["started"] += 1
                            save(ledger_path, ledger)
                        # API-key runs keep the original call, so existing callers
                        # and test doubles of execute() stay valid.
                        trial = (
                            harbor.execute(task, agent, model, auth)
                            if auth == "plan"
                            else harbor.execute(task, agent, model)
                        )
                    if agent in harbor.PROVIDERS:
                        secret = os.environ.get(harbor.credential(agent, auth))
                        leaked = harbor.scrub(folder, secret)
                        if leaked:
                            row["redacted_files"] = leaked
                        if any("/artifacts/app/" in f"/{name}" for name in leaked):
                            raise ValueError("agent wrote its credential into the workspace")
                    if auth == "plan" and harbor.plan_limit(trial):
                        # Not the agent's failure: park the attempt so --resume runs it again.
                        halted = "plan usage limit reached, rerun with --resume after it resets"
                        (folder / "job").rename(folder / f"paused-{ledger['started']}")
                        (folder / "started").unlink()
                        row["paused"] = halted
                        save(record, row)
                        rows.append(row)
                        continue
                    workspace, raw = harbor.collect(trial)
                    if raw.get("agent_info", {}).get("name", agent) != agent:
                        raise ValueError("Harbor agent mismatch")
                    usage = raw.get("agent_result") or {}
                    row.update(
                        harbor_id=raw["id"],
                        reported={
                            k: usage.get(k)
                            for k in (
                                "n_input_tokens",
                                "n_output_tokens",
                                "n_cache_tokens",
                                "cost_usd",
                            )
                        },
                        seconds=harbor.duration(raw),
                        agent_info=raw.get("agent_info"),
                        cost_usd=billed(agent, auth, usage),
                        requested_isolation="docker/provider-allowlist"
                        if agent in harbor.PROVIDERS
                        else "docker/no-network",
                    )
                    if auth == "plan":
                        row["auth"] = "plan"
                    row.update(trials.judge(repo, case, workspace, folder, check))
                except ERRORS as exc:
                    row["error"] = str(exc)
                save(record, row)
                rows.append(row)
    result.update(trials.report(rows, result["agents"], [c.sha for c in mined.cases]))
    save(out / "report.json", result)
    (out / "report.md").write_text(trials.markdown(result))
    return result


def launch(args: argparse.Namespace) -> int:
    try:
        result = compare(args)
        print(json.dumps(result, indent=2))
        return int(any("error" in r for r in result.get("trials", [])))
    except ERRORS as exc:
        print(f"forge bench: {exc}", file=sys.stderr)
        return 2


def run(args: argparse.Namespace) -> int | None:
    return launch(args) if args.command == "bench" else None
