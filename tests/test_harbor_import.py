"""Import a recorded Harbor job: every trial re-judged, nothing taken on Harbor's word."""

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from forge import cli_agents, gitutil, scorecard
from forge.bench import harbor_import
from forge.commands import bench
from forge.execution import harbor


def commit(repo: Path, message: str, files: dict[str, str]) -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    gitutil.run_git(repo, "add", "-A")
    gitutil.run_git(repo, "commit", "-qm", message)
    return gitutil.resolve(repo, "HEAD")


def history(tmp: Path) -> tuple[Path, list[tuple[str, str]]]:
    """Two fixes, each with a test that fails before it and passes after it."""
    repo = tmp / "repo"
    repo.mkdir()
    gitutil.run_git(repo, "init", "-q")
    gitutil.run_git(repo, "config", "user.name", "fixture")
    gitutil.run_git(repo, "config", "user.email", "fixture@example.invalid")
    base = commit(repo, "base", {"a.py": "value = 1\n", "b.py": "value = 1\n"})
    test_a = "from a import value\n\ndef test_a():\n    assert value == 2\n"
    fix_a = commit(repo, "Fix a (#1)", {"a.py": "value = 2\n", "tests/test_a.py": test_a})
    test_b = "from b import value\n\ndef test_b():\n    assert value == 3\n"
    fix_b = commit(repo, "Fix b (#2)", {"b.py": "value = 3\n", "tests/test_b.py": test_b})
    return repo, [(base, fix_a), (fix_a, fix_b)]


def tasks(tmp: Path, pairs: list[tuple[str, str]]) -> Path:
    source = tmp / "dataset"
    for name, (parent, sha) in zip(("fix-a", "fix-b"), pairs, strict=True):
        (source / name).mkdir(parents=True)
        (source / name / "instruction.md").write_text(f"Make {name} right")
        (source / name / "task.toml").write_text(
            f'[metadata]\ncommit_sha="{sha}"\nparent_sha="{parent}"\n'
        )
    return source


def check(command: str, tree: Path) -> int:
    words = shlex.split(command)
    words[0] = sys.executable
    return subprocess.run(
        words,
        cwd=tree,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONPATH": str(tree)},
        stdout=subprocess.DEVNULL,
        check=False,
    ).returncode


def trial(
    job: Path,
    name: str,
    repo: Path,
    base: str,
    task: str,
    agent: dict[str, Any],
    edits: dict[str, str] | None = None,
    **extra: Any,
) -> Path:
    """Write one trial the way Harbor records it: result.json and the /app artifact."""
    folder = job / name
    app = folder / "artifacts" / "app"
    gitutil.export_tree(repo, base, app)
    for path, text in (edits or {}).items():
        (app / path).write_text(text)
    (folder / "artifacts" / "manifest.json").write_text(
        json.dumps(
            [dict(source="/app", type="directory", destination="artifacts/app", status="ok")]
        )
    )
    raw = dict(
        id=name + "-id",
        task_name=task,
        trial_name=name,
        agent_info=agent,
        agent_result=dict(cost_usd=0.5, n_input_tokens=10),
        verifier_result=dict(rewards=dict(reward=1.0)),
        **extra,
    )
    (folder / "result.json").write_text(json.dumps(raw))
    return folder


@pytest.fixture
def scored(monkeypatch: pytest.MonkeyPatch) -> None:
    card = Mock(gate="pass", fingerprint="fixture")
    card.model_dump_json.return_value = "{}"
    monkeypatch.setattr(scorecard, "score", Mock(return_value=card))


def test_import_rejudges_and_keeps_incomplete_apart(tmp_path: Path, scored: None) -> None:
    repo, pairs = history(tmp_path)
    source = tasks(tmp_path, pairs)
    job = tmp_path / "job"
    codex = dict(name="codex", model_info=dict(name="m1", provider="openai"))
    nop = dict(name="nop")
    (base_a, _), (base_b, _) = pairs
    # codex fixes a, then a second attempt at a crashes; it fixes b too.
    trial(job, "t1", repo, base_a, "fix-a", codex, {"a.py": "value = 2\n"}, started_at="1")
    trial(job, "t2", repo, base_a, "fix-a", codex, exception_info={"x": 1}, started_at="2")
    trial(job, "t3", repo, base_b, "fix-b", codex, {"b.py": "value = 3\n"})
    # nop changes nothing on a, and Harbor's verifier wrongly claims a pass. No trial on b.
    trial(job, "t4", repo, base_a, "fix-a", nop)
    trial(job, "t5", repo, base_a, "not-a-task", nop)

    out = tmp_path / "out"
    result = harbor_import.import_job(repo, job, source, out, check)

    assert list(result["agents"]) == ["codex=openai/m1", "nop"]
    assert result["available"] == 2 and result["attempts"] == 5
    assert result["excluded_trials"] == [
        dict(harbor_id="t5-id", task_name="not-a-task", reason="task not in dataset")
    ]
    assert result["agents"]["codex=openai/m1"]["Mergeable@1"] == 1.0
    assert result["agents"]["nop"]["incomplete"] == 1
    rows = {r.get("harbor_id", "missing"): r for r in result["trials"]}
    assert rows["t1-id"]["approved"] and rows["t1-id"]["attempt"] == 1
    assert rows["t2-id"]["attempt"] == 2 and rows["t2-id"]["error"].startswith("incomplete")
    assert "approved" not in rows["t2-id"]
    assert rows["t4-id"]["passed"] is False and rows["t4-id"]["reported"]["verifier"] == {
        "reward": 1.0
    }
    assert rows["missing"]["agent"] == "nop" and rows["missing"]["task"] == pairs[1][1]
    assert rows["missing"]["error"].startswith("incomplete")
    assert rows["t1-id"]["isolation"] == harbor_import.ISOLATION
    assert json.loads((out / "report.json").read_text())["agents"] == result["agents"]
    assert (out / rows["t1-id"]["trial_id"] / "candidate.patch").read_text().count("a.py")
    assert "re-judged by Forge" in (out / "report.md").read_text()


def test_import_metrics(tmp_path: Path, scored: None) -> None:
    repo, pairs = history(tmp_path)
    source = tasks(tmp_path, pairs)
    job = tmp_path / "job"
    oracle = dict(name="oracle")
    trial(job, "a", repo, pairs[0][0], "fix-a", oracle, {"a.py": "value = 2\n"})
    trial(job, "b", repo, pairs[1][0], "fix-b", oracle, exception_info={"boom": True})
    result = harbor_import.import_job(repo, job, source, tmp_path / "out", check)
    oracle_m = result["agents"]["oracle"]
    assert oracle_m["Pass@1"] == 0.5 and oracle_m["Mergeable@1"] == 0.5
    assert oracle_m["incomplete"] == 1 and oracle_m["cost_usd"] == 1.0


def test_duplicate_and_linked_trials_are_refused(tmp_path: Path) -> None:
    job = tmp_path / "job"
    for name in ("one", "two"):
        (job / name).mkdir(parents=True)
        (job / name / "result.json").write_text(json.dumps(dict(id="same")))
    with pytest.raises(ValueError, match="duplicate"):
        harbor_import.read_job(job)
    (job / "two" / "result.json").write_text(json.dumps(dict(id="other")))
    (job / "three").symlink_to(job / "one")
    with pytest.raises(ValueError, match="linked"):
        harbor_import.read_job(job)
    with pytest.raises(ValueError, match="no trials"):
        harbor_import.read_job(tmp_path / "job" / "one")


def test_agent_labels() -> None:
    assert harbor_import.label(dict(agent_info=dict(name="nop"))) == "nop"
    named = dict(agent_info=dict(name="claude-code", model_info=dict(name="m", provider="p")))
    assert harbor_import.label(named) == "claude-code=p/m"
    with pytest.raises(ValueError, match="agent"):
        harbor_import.label(dict(id="x", agent_info=dict(name="a,b")))


def test_cli(tmp_path: Path, scored: None, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, pairs = history(tmp_path)
    source = tasks(tmp_path, pairs)
    job = tmp_path / "job"
    for (base, _), name in zip(pairs, ("fix-a", "fix-b"), strict=True):
        trial(job, name, repo, base, name, dict(name="nop"))
    monkeypatch.setattr(harbor, "preflight", lambda *a: "fixture")
    monkeypatch.setattr(harbor, "test_tree", lambda image, command, tree: check(command, tree))
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    cli_agents.add_parsers(sub)
    bench.add_parsers(sub)
    words = ["bench", "import", "--format", "harbor", str(job), "--repo", str(repo)]
    args = parser.parse_args([*words, "--out", str(tmp_path / "out")])
    with pytest.raises(ValueError, match="--dataset"):
        harbor_import.from_args(args)
    args = parser.parse_args([*words, "--dataset", str(source), "--out", str(tmp_path / "o")])
    assert bench.launch(args) == 0
    assert json.loads((tmp_path / "o" / "report.json").read_text())["agents"]["nop"]["Pass@1"] == 0
    args = parser.parse_args([*words, "--dataset", str(source), "--agents", "codex"])
    args.out = tmp_path / "o2"
    assert bench.launch(args) == 2
