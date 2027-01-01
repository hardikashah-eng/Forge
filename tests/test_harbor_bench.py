"""Exercise the actual miner, CLI, git reconstruction, suite locking and replay."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from forge import cli_agents, gitutil, scorecard
from forge.bench import trials
from forge.commands import bench
from forge.execution import harbor


def history(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    git = gitutil.run_git
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "calc.py").write_text("value = 1\n")
    (repo / "old.py").write_text("old = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    (repo / "old.py").unlink()
    (repo / "new.py").write_text("new = 2\n")
    (repo / "calc.py").write_text("value = 2\n")
    (repo / "tests").mkdir()
    (repo / "tests/test_calc.py").write_text(
        "from calc import value\n\ndef test_value():\n    assert value == 2\n"
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Double the value (#7)")
    return repo


def args_for(*words: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    cli_agents.add_parsers(sub)
    bench.add_parsers(sub)
    return parser.parse_args(words)


def check(image: str, command: str, tree: Path) -> int:
    return subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_calc.py",
        ],
        cwd=tree,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
    ).returncode


def fake_agent(task: Path, agent: str, model: str, auth: str = "api-key") -> Path:
    dest = task.parent / "job" / "trial"
    root = dest / "artifacts" / "app"
    shutil.copytree(task / "environment" / "base", root)
    assert not (root / ".git").exists()
    assert not (root / "tests/test_calc.py").exists()
    if agent == "oracle":
        subprocess.run(
            ["git", "apply", str(task / "solution" / "reference.patch")], cwd=root, check=True
        )
    else:
        assert not (task / "solution").exists()
    (root.parent / "manifest.json").write_text(
        json.dumps(
            [dict(source="/app", type="directory", destination="artifacts/app", status="ok")]
        )
    )
    (dest / "result.json").write_text(json.dumps(dict(id=task.parent.name, agent_result={})))
    return dest


def test_compare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = history(tmp_path)
    out = tmp_path / "run"
    monkeypatch.setattr(harbor, "preflight", lambda *a: "fixture")
    monkeypatch.setattr(harbor, "test_tree", check)
    execution = Mock(side_effect=fake_agent)
    monkeypatch.setattr(harbor, "execute", execution)
    card = Mock(gate="pass", fingerprint="test")
    card.model_dump_json.return_value = "{}"
    monkeypatch.setattr(scorecard, "score", Mock(return_value=card))
    args = args_for(
        "agent", "compare", "--agents", "nop,oracle", "--repo", str(repo), "--out", str(out)
    )
    assert cli_agents.run(args) == 0
    r = json.loads((out / "report.json").read_text())
    assert r["available"] == 1 and r["requested"] == 20
    assert r["agents"]["nop"]["Pass@1"] == 0
    assert r["agents"]["oracle"]["Mergeable@1"] == 1
    patch = (out / r["trials"][1]["trial_id"] / "candidate.patch").read_text()
    assert "old.py" in patch and "new.py" in patch and "test_calc" not in patch
    args.resume = True
    assert bench.compare(args) == r
    args.operation = "rejudge"
    assert bench.compare(args) == r
    assert execution.call_count == 2
    args.trials = 3
    with pytest.raises(ValueError, match="configuration"):
        bench.compare(args)


def test_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = history(tmp_path)
    task = tmp_path / "dataset" / "case"
    task.mkdir(parents=True)
    head = gitutil.resolve(repo, "HEAD")
    base = gitutil.resolve(repo, "HEAD~1")
    (task / "instruction.md").write_text("Fix the example")
    (task / "task.toml").write_text(f'[metadata]\ncommit_sha="{head}"\nparent_sha="{base}"')
    monkeypatch.setattr(harbor, "preflight", lambda *a: "fixture")
    monkeypatch.setattr(harbor, "test_tree", check)
    args = args_for(
        "bench", "import", str(task.parent), "--repo", str(repo), "--out", str(tmp_path / "out")
    )
    assert bench.compare(args)["available"] == 1
    manifest = (tmp_path / "out/benchmark.v1/suite.yaml").read_text()
    assert "Fix the example" in manifest
    (task / "task.toml").write_text(f'[metadata]\ncommit_sha="{head}"\nparent_sha="wrong"')
    args.out = tmp_path / "bad"
    with pytest.raises(ValueError, match="wrong parent"):
        bench.compare(args)


def test_missing_and_linked_artifacts(tmp_path: Path) -> None:
    (tmp_path / "result.json").write_text('{"id":"123"}')
    a = tmp_path / "artifacts"
    a.mkdir()
    (a / "manifest.json").write_text("[]")
    with pytest.raises(ValueError, match="missing"):
        harbor.collect(tmp_path)
    (a / "manifest.json").write_text(
        '[{"source":"/app","destination":"artifacts/app","type":"directory","status":"ok"}]'
    )
    (a / "app").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="invalid"):
        harbor.collect(tmp_path)


def test_plan_and_legacy_compare() -> None:
    args = args_for(
        "agent",
        "compare",
        "--agents",
        "codex=a,claude-code=b,gemini-cli=c",
        "--limit",
        "50",
        "--trials",
        "3",
        "--provider-cap",
        "1",
        "--budget",
        "400",
    )
    assert bench.plan(args, 50)["attempts"] == 450
    assert not bench.plan(args, 50)["within_budget"]
    assert bench.plan(args, 42)["attempts"] == 378
    args.trials = 0
    with pytest.raises(ValueError):
        bench.plan(args, 42)
    legacy = args_for("agent", "compare", "--registry", "example", "a", "b")
    assert legacy.names == ["a", "b"] and not legacy.agents


def test_cost_and_missing_evidence() -> None:
    rows: list[dict[str, Any]] = [
        dict(
            agent="a",
            task="x",
            attempt=i,
            trial_id=str(i),
            approved=i == 2,
            passed=True,
            cost_usd=1,
        )
        for i in (1, 2)
    ]
    metrics = trials.report(rows, ["a"], ["x"])["agents"]["a"]
    assert metrics["cost_per_approved"] == 2 and metrics["Mergeable@1"] == 0
    assert metrics["unstable_tasks"] == ["x"]
    rows[0].pop("cost_usd")
    assert trials.report(rows, ["a"], ["x"])["agents"]["a"]["cost_usd"] is None
    with pytest.raises(ValueError, match="duplicate"):
        trials.report(rows * 2, ["a"], ["x"])


@pytest.mark.skipif(os.environ.get("FORGE_HARBOR_LIVE") != "1", reason="requires Docker and Harbor")
def test_live_harbor(tmp_path: Path) -> None:
    repo = history(tmp_path)
    args = args_for(
        "agent",
        "compare",
        "--repo",
        str(repo),
        "--agents",
        "nop,oracle",
        "--out",
        str(tmp_path / "run"),
    )
    r = bench.compare(args)
    assert not any("error" in t for t in r["trials"]), r["trials"]
    assert r["agents"]["oracle"]["Pass@1"] == 1
    assert r["agents"]["nop"]["Pass@1"] == 0


def test_settings_do_not_authorize_spend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from forge.bench import settings

    monkeypatch.delenv("FORGE_CODEX_MODEL", raising=False)
    config = tmp_path / ".forge/benchmark.yaml"
    config.parent.mkdir()
    config.write_text("tasks: 3\ntrials: 2\nmodels:\n  codex: openai/demo\n")
    args = args_for(
        "agent", "compare", "--repo", str(tmp_path), "--agents", "codex", "--limit", "2"
    )
    resolved = settings.configure(args)
    assert resolved.limit == 2 and resolved.trials == 2
    assert resolved.agents == "codex=openai/demo" and not resolved.allow_provider
    config.write_text("allow_provider: true\n")
    with pytest.raises(ValueError):
        settings.configure(args)


def test_blind_spot(tmp_path: Path) -> None:
    from forge.bench import dataset

    repo = history(tmp_path)
    (repo / "infra").mkdir()
    (repo / "infra/config.yaml").write_text("enabled: true\n")
    gitutil.run_git(repo, "add", ".")
    gitutil.run_git(repo, "commit", "-qm", "Config only (#8)")
    head = gitutil.resolve(repo, "HEAD")
    mined = dataset.discover(repo, head, 1, lambda cmd, path: int(path.name == "before"))
    areas = dataset.coverage(repo, head, mined)
    assert areas["infra"]["task_share"] == 0 and areas["infra"]["history_share"] == 0.5


def test_prompt_audit_rejects_literal_solution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = history(tmp_path)
    from forge import suite_mine
    from forge.bench import dataset

    case = next(suite_mine.candidates(repo, "HEAD", suite_mine.DEFAULT_TESTS))
    clear = dataset.prompt_audit(repo, case)
    assert clear["status"] == "screened-no-literal-match"
    assert len(clear["prompt_sha256"]) == 64
    case.message = "Implement value = 2 in the example"
    flagged = dataset.prompt_audit(repo, case)
    assert flagged["status"] == "requires-review"
    assert flagged["prompt_sha256"] != clear["prompt_sha256"]
    assert "value = 2" not in json.dumps(flagged)
    gitutil.run_git(repo, "commit", "--amend", "-qm", case.message)
    monkeypatch.setattr(harbor, "preflight", lambda *a: "fixture")
    monkeypatch.setattr(harbor, "test_tree", check)
    out = tmp_path / "blocked"
    args = args_for("bench", "prepare", "--repo", str(repo), "--out", str(out))
    with pytest.raises(ValueError, match="no eligible tasks"):
        bench.compare(args)
    assert not (out / "benchmark.v1").exists()
    assert "prompt may reveal" in (out / "dataset.json").read_text()


def test_review_receipt_binds_exact_prompt_set(tmp_path: Path) -> None:
    from forge.bench import dataset

    audits = {"task-a": {"prompt_sha256": "a"}, "task-b": {"prompt_sha256": "b"}}
    review = tmp_path / "reviewed.json"
    with pytest.raises(ValueError, match="requires --reviewed-prompts"):
        dataset.require_reviewed_prompts(None, audits)
    review.write_text(json.dumps({"task-a": "a"}))
    with pytest.raises(ValueError, match="do not match"):
        dataset.require_reviewed_prompts(review, audits)
    review.write_text(json.dumps({"task-a": "a", "task-b": "b"}))
    dataset.require_reviewed_prompts(review, audits)
    audits["task-b"]["prompt_sha256"] = "c"
    with pytest.raises(ValueError, match="do not match"):
        dataset.require_reviewed_prompts(review, audits)
