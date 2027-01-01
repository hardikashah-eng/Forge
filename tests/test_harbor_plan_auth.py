"""Claude Code on a Claude plan sign-in: capped by runs, paused at plan limits, no leaks."""

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from forge import scorecard
from forge.bench import dataset, trials
from forge.commands import bench
from forge.execution import harbor
from tests.test_harbor_bench import args_for, check, fake_agent, history

TOKEN = "sk-ant-oat01-" + "x" * 40  # noqa: S105 - test value


def plan_args(*extra: str) -> Any:
    return args_for(
        "agent",
        "compare",
        "--agents",
        "claude-code=anthropic/demo",
        "--limit",
        "2",
        "--trials",
        "3",
        "--claude-auth",
        "plan",
        *extra,
    )


def test_plan_runs_replace_the_dollar_cap() -> None:
    with pytest.raises(ValueError, match="--plan-runs"):
        bench.plan(plan_args(), 2)
    proposal = bench.plan(plan_args("--plan-runs", "6"), 2)
    assert proposal["max_usd"] == 0 and proposal["plan_runs"] == 6
    assert proposal["auth"] == "plan" and proposal["within_budget"]
    mixed = plan_args("--plan-runs", "6")
    mixed.agents = "claude-code=anthropic/demo,codex=openai/demo"
    with pytest.raises(ValueError, match="provider-cap"):
        bench.plan(mixed, 2)
    api = bench.plan(args_for("agent", "compare", "--agents", "nop", "--limit", "1"), 1)
    assert "auth" not in api and "plan_runs" not in api


def test_plan_sign_in_is_the_only_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="claude-code only"):
        harbor.credential("codex", "plan")
    assert harbor.credential("claude-code") == "ANTHROPIC_API_KEY"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "api-key-value")
    monkeypatch.setenv(harbor.PLAN_TOKEN, TOKEN)
    (tmp_path / "job/t").mkdir(parents=True)
    (tmp_path / "job/t/result.json").write_text("{}")
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    harbor.execute(tmp_path / "task", "claude-code", "anthropic/demo", "plan")
    env = run.call_args.kwargs["env"]
    assert env[harbor.PLAN_TOKEN] == TOKEN and env["CLAUDE_FORCE_OAUTH"] == "1"
    assert "ANTHROPIC_API_KEY" not in env
    harbor.execute(tmp_path / "task", "claude-code", "anthropic/demo")
    env = run.call_args.kwargs["env"]
    assert env["ANTHROPIC_API_KEY"] == "api-key-value"
    assert harbor.PLAN_TOKEN not in env and "CLAUDE_FORCE_OAUTH" not in env


def test_scrub_and_limit_detection(tmp_path: Path) -> None:
    (tmp_path / "job/t/artifacts/app").mkdir(parents=True)
    (tmp_path / "job/t/agent.log").write_text(f"env {TOKEN} end")
    (tmp_path / "job/t/artifacts/app/x.py").write_text("ok = 1\n")
    assert harbor.scrub(tmp_path, TOKEN) == ["job/t/agent.log"]
    assert (tmp_path / "job/t/agent.log").read_text() == "env [redacted] end"
    assert harbor.scrub(tmp_path, None) == [] and harbor.scrub(tmp_path, "short") == []
    result = tmp_path / "job/t/result.json"
    for message, hit in [
        ("You\u2019ve hit your session limit \u00b7 resets 3pm", True),
        ("You've hit your weekly limit", True),
        ("Usage credits ran out before the response was finished.", True),
        ("AssertionError: the agent's tests failed", False),
    ]:
        result.write_text(json.dumps({"exception_info": {"message": message}}))
        assert harbor.plan_limit(result.parent) is hit
    result.write_text("{}")
    assert not harbor.plan_limit(result.parent)


def limited_agent(calls: list[str], leak: bool = False) -> Any:
    def run(task: Path, agent: str, model: str, auth: str = "api-key") -> Path:
        assert auth == "plan"
        calls.append(task.parent.name)
        dest = fake_agent(task, "nop", model)
        app = dest / "artifacts/app"
        (app / "old.py").unlink()
        (app / "new.py").write_text("new = 2\n")
        (app / "calc.py").write_text("value = 2\n")
        if len(calls) == 1:
            info = {"message": "Claude Code exited: You've hit your session limit"}
            (dest / "result.json").write_text(json.dumps({"id": "x", "exception_info": info}))
        else:
            usage = {"n_input_tokens": 100, "n_output_tokens": 20, "cost_usd": 0.5}
            row = {"id": task.parent.name, "agent_result": usage}
            row["agent_info"] = {"name": "claude-code"}
            (dest / "result.json").write_text(json.dumps(row))
            if leak:
                (dest / "artifacts/app/notes.txt").write_text(TOKEN)
        return dest

    return run


def setup(monkeypatch: pytest.MonkeyPatch, agent: Any) -> Mock:
    monkeypatch.setattr(harbor, "preflight", lambda *a: "fixture")
    monkeypatch.setattr(harbor, "test_tree", check)
    monkeypatch.setattr(dataset, "require_reviewed_prompts", lambda *a: None)
    monkeypatch.setenv(harbor.PLAN_TOKEN, TOKEN)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    card = Mock(gate="pass", fingerprint="test")
    card.model_dump_json.return_value = "{}"
    monkeypatch.setattr(scorecard, "score", Mock(return_value=card))
    execution = Mock(side_effect=agent)
    monkeypatch.setattr(harbor, "execute", execution)
    return execution


def test_plan_limit_pauses_and_resumes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    execution = setup(monkeypatch, limited_agent(calls))
    out = tmp_path / "run"
    args = plan_args(
        "--repo", str(history(tmp_path)), "--out", str(out), "--allow-provider", "--plan-runs", "4"
    )
    args.trials = 2
    first = bench.compare(args)
    assert first["partial"] and first["paused"] == 2 and execution.call_count == 1
    summary = first["agents"]["claude-code=anthropic/demo"]
    assert summary["Pass@1"] is None and summary["incomplete"] == 0
    assert "Paused: 2 attempts" in (out / "report.md").read_text()
    assert len(list(out.glob("*/paused-1"))) == 1 and not list(out.glob("*/started"))
    args.resume = True
    done = bench.compare(args)
    assert "partial" not in done and execution.call_count == 3
    summary = done["agents"]["claude-code=anthropic/demo"]
    assert summary["Pass@1"] == 1 and summary["cost_usd"] is None
    assert summary["auth"] == "plan" and summary["plan_tokens"] == 240
    assert all(r["cost_usd"] is None and r["reported"]["cost_usd"] == 0.5 for r in done["trials"])
    assert json.loads((out / "plan-ledger.json").read_text())["started"] == 3
    assert "plan, 240 tokens" in (out / "report.md").read_text()
    assert TOKEN not in "".join(p.read_text() for p in out.rglob("*.json"))


def test_caps_stop_new_plan_trials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = ["skip the limit"]
    execution = setup(monkeypatch, limited_agent(calls))
    args = plan_args("--repo", str(history(tmp_path)), "--allow-provider", "--plan-runs", "2")
    args.trials, args.out = 2, tmp_path / "tokens"
    args.plan_tokens = 100
    r = bench.compare(args)
    assert execution.call_count == 1 and r["paused"] == 1
    assert "--plan-tokens 100 reached (120 used)" in r["trials"][1]["paused"]
    rows: list[trials.Row] = [{"auth": "plan", "reported": {"n_input_tokens": None}}]
    assert trials.tokens(rows[0]) == 0
    args.plan_tokens, args.resume, args.plan_runs = None, True, 1
    with pytest.raises(ValueError, match="exceed --plan-runs"):
        bench.compare(args)
    args.plan_runs = 2
    assert "partial" not in bench.compare(args) and execution.call_count == 2
    assert bench.plan_stop(args, {"started": 2}, []) == "--plan-runs 2 trials already started"


def test_token_in_workspace_is_not_graded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = ["skip the limit"]
    setup(monkeypatch, limited_agent(calls, leak=True))
    out = tmp_path / "leak"
    args = plan_args(
        "--repo", str(history(tmp_path)), "--out", str(out), "--allow-provider", "--plan-runs", "1"
    )
    args.trials = 1
    r = bench.compare(args)
    row = r["trials"][0]
    assert row["error"] == "agent wrote its credential into the workspace"
    assert any(name.endswith("artifacts/app/notes.txt") for name in row["redacted_files"])
    assert not any(TOKEN.encode() in p.read_bytes() for p in out.rglob("*") if p.is_file())
    assert not list(out.glob("*/candidate.patch"))
