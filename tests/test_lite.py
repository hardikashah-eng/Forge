"""Forge Lite (``forge score --lite``), ``forge init`` and the reusable Lite workflow."""

import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from forge import cli, init, policy
from forge.commands.lite import LITE_DIMENSIONS
from tests.test_compliance import _commit, _repo

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40

TESTS = """def test_parse() -> None:
    assert int("1") == 1


def test_other() -> None:
    assert len("x") == 1
"""
WEAKER = """def test_parse() -> None:
    assert int("1") == 1
"""


def _change(tmp_path: Path) -> tuple[Path, str, str]:
    """A PR that deletes a test: test integrity catches it without running anything."""
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "tests/test_pkg.py": TESTS}, "base")
    head = _commit(repo, {"tests/test_pkg.py": WEAKER}, "head")
    return repo, base, head


def test_lite_scores_compliance_and_scope_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _change(tmp_path)
    code = cli.main(["score", "--lite", "--repo", str(repo), "--base", base, "--head", head,
                     "--json", "--fail-on", "never"])  # fmt: skip
    card = json.loads(capsys.readouterr().out)
    assert code == 0
    by_id = {d["id"]: d for d in card["dimensions"]}
    assert sorted(by_id) == sorted(LITE_DIMENSIONS)
    compliance = by_id["compliance"]
    assert compliance["gate"] != "pass"  # the deleted test, found from the diff alone


@pytest.mark.parametrize("extra", [["--only", "risk"], ["--allow-exec"]])
def test_lite_refuses_full_gate_options(tmp_path: Path, extra: list[str]) -> None:
    repo, base, head = _change(tmp_path)
    with pytest.raises(SystemExit) as stop:
        cli.main(["score", "--lite", "--repo", str(repo), "--base", base, "--head", head, *extra])
    assert stop.value.code == 2


def test_init_writes_a_pinned_caller_and_a_shadow_policy(tmp_path: Path) -> None:
    written = init.write(tmp_path, SHA)
    assert written == [init.WORKFLOW, init.POLICY]
    flow = yaml.safe_load((tmp_path / init.WORKFLOW).read_text())
    job = flow["jobs"]["forge"]
    assert job["uses"] == f"{init.FORGE_REPO}/{init.REUSABLE}@{SHA}"
    assert job["with"]["forge-ref"] == SHA
    assert flow["permissions"] == {}
    loaded = policy.load(tmp_path)
    assert loaded.policy.gate.mode == "shadow"
    assert len((tmp_path / init.WORKFLOW).read_text().splitlines()) <= 20


def test_init_never_overwrites_without_force(tmp_path: Path) -> None:
    (tmp_path / ".forge").mkdir()
    (tmp_path / init.POLICY).write_text("version: 1\n")
    with pytest.raises(init.InitError, match="already exist"):
        init.write(tmp_path, SHA)
    assert not (tmp_path / init.WORKFLOW).exists()
    init.write(tmp_path, SHA, enforce=True, force=True)
    assert policy.load(tmp_path).policy.gate.mode == "enforce"


@pytest.mark.parametrize("ref", ["main", "v1", "a" * 39, "A" * 40])
def test_init_pins_a_full_commit(tmp_path: Path, ref: str) -> None:
    with pytest.raises(init.InitError, match="full 40-character"):
        init.write(tmp_path, ref)


def test_init_cli(tmp_path: Path) -> None:
    assert cli.main(["init", "--repo", str(tmp_path), "--forge-ref", SHA]) == 0
    assert cli.main(["init", "--repo", str(tmp_path), "--forge-ref", SHA]) == 2
    assert cli.main(["init", "--repo", str(tmp_path / "x"), "--forge-ref", "main"]) == 2


def _reusable() -> dict[Any, Any]:
    loaded = yaml.safe_load((ROOT / init.REUSABLE).read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_the_reusable_workflow_is_callable_and_least_privilege() -> None:
    flow = _reusable()
    call = (flow.get("on") or flow[True])["workflow_call"]
    assert call["inputs"]["forge-ref"]["required"] is True
    assert flow["permissions"] == {}
    job = flow["jobs"]["lite"]
    assert job["permissions"] == {"contents": "read", "pull-requests": "write"}
    checkout = job["steps"][0]
    assert checkout["with"]["persist-credentials"] is False
    text = (ROOT / init.REUSABLE).read_text()
    assert "${{ secrets." not in text and "forge score --lite" in text


def _script(name: str) -> str:
    step = next(s for s in _reusable()["jobs"]["lite"]["steps"] if s.get("name") == name)
    return str(step["run"])


@pytest.mark.parametrize(("policy_text", "gate", "expected_exit", "fail_on"), [
    ("gate:\n  mode: shadow\n", "block", 0, "never"),
    ("", "block", 1, "block"),
    ("", "pass", 0, "block"),
])  # fmt: skip
def test_the_score_step_honours_shadow_mode(
    tmp_path: Path, policy_text: str, gate: str, expected_exit: int, fail_on: str
) -> None:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {"README.md": "x\n"}
    if policy_text:
        files[".forge/policy.yaml"] = policy_text
    _commit(repo, files, "base")
    subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", "HEAD"],
                   check=True)  # fmt: skip
    stub = tmp_path / "bin" / "forge"
    stub.parent.mkdir()
    exit_code = 1 if gate == "block" else 0
    never = 'case "$*" in *"--fail-on never"*) exit 0;; esac'
    stub.write_text("#!/bin/sh\n"
                    f'echo "$@" > "{tmp_path}/args"\n'
                    f"echo '{{\"gate\": \"{gate}\"}}'\n"
                    f"{never}\nexit {exit_code}\n")  # fmt: skip
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{stub.parent}:{os.environ['PATH']}", "BASE_REF": "main",
           "FAIL_ON": "block", "PR": "7", "SAME_REPO": "false", "COMMENT": "true",
           "GITHUB_OUTPUT": str(tmp_path / "out"),
           "GITHUB_STEP_SUMMARY": str(tmp_path / "sum")}  # fmt: skip
    run = subprocess.run(["bash", "-e", "-c", _script("Score (Lite)")], cwd=repo, env=env,
                         capture_output=True, text=True)  # fmt: skip
    assert run.returncode == expected_exit, run.stderr
    args = (tmp_path / "args").read_text()
    assert f"--fail-on {fail_on}" in args and "--lite" in args
    assert "--comment-pr" not in args  # a fork PR gets no comment
    assert re.search(rf"gate={gate}", (tmp_path / "out").read_text())


def test_doctor_calls_lite_a_start_not_the_gate(tmp_path: Path) -> None:
    from forge import doctor

    repo = _repo(tmp_path)
    files: dict[str, str | None] = {str(p): t for p, t in init.render(SHA).items()}
    head = _commit(repo, files, "init")
    setup = doctor.Setup(repo, head, "main")
    checks = {c.id: c for c in doctor.run(setup)}
    assert checks["gate.workflow"].status == "warn"
    assert "Forge Lite" in checks["gate.workflow"].message
    assert "gate.trigger" not in checks
