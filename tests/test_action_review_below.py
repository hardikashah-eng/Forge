"""The composite action (action.yml) leaves the review threshold to the trusted policy.

``forge check --review-below N`` replaces the policy's ``gate.review_below``. The action
used to pass ``--review-below 80`` on every run (its input's default), so a threshold the
target branch's reviewed ``.forge/policy.yaml`` sets was never applied. These tests run the
action's own script with bash, the way GitHub runs a composite step, against a stand-in
``forge`` that records its arguments and answers with a verdict.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from forge.compliance import Verdict

ROOT = Path(__file__).resolve().parents[1]
ACTION = ROOT / "action.yml"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")

# Stand-in for `forge`: records its arguments, prints a verdict, exits like `forge check`.
FAKE_FORGE = """\
import json, os, sys
with open(os.environ["FAKE_FORGE_ARGS"], "w") as fh:
    json.dump(sys.argv[1:], fh)
sys.stdout.write(open(os.environ["FAKE_FORGE_VERDICT"]).read())
sys.exit(int(os.environ.get("FAKE_FORGE_EXIT", "0")))
"""


def _action() -> dict[str, Any]:
    yaml = importlib.import_module("yaml")
    data: dict[str, Any] = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
    return data


def _step() -> dict[str, Any]:
    step: dict[str, Any] = next(s for s in _action()["runs"]["steps"] if s.get("id") == "forge")
    return step


def _verdict() -> str:
    verdict = Verdict(base="b" * 40, head="c" * 40, policy_revision="b" * 40, score=100,
                      gate="pass", reasons=[], incomplete_evidence=[], languages=[],
                      standards_sources={}, fingerprint="0" * 64)  # fmt: skip
    return verdict.model_dump_json()


def _executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _run(tmp_path: Path, inputs: dict[str, str], exit_code: int = 0
         ) -> tuple[subprocess.CompletedProcess[str], list[str]]:  # fmt: skip
    """Run the scoring step with ``inputs`` over the action's defaults; (process, forge argv)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _executable(bin_dir / "forge", f"#!{sys.executable}\n{FAKE_FORGE}")
    _executable(bin_dir / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    (tmp_path / "verdict.json").write_text(_verdict(), encoding="utf-8")
    values = {name: str(spec.get("default", "")) for name, spec in _action()["inputs"].items()}
    values.update(inputs)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), os.environ.get("PYTHONPATH", "")]),
        "HOME": str(tmp_path),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        "GITHUB_OUTPUT": str(tmp_path / "output.txt"),
        "FAKE_FORGE_ARGS": str(tmp_path / "args.json"),
        "FAKE_FORGE_VERDICT": str(tmp_path / "verdict.json"),
        "FAKE_FORGE_EXIT": str(exit_code),
    }
    for name, expression in _step()["env"].items():
        key = expression.removeprefix("${{").removesuffix("}}").strip()
        if key.startswith("inputs."):
            env[name] = values[key.removeprefix("inputs.")]
        elif key == "github.event.pull_request.number":
            env[name] = "7"
    script = tmp_path / "step.sh"
    script.write_text(_step()["run"], encoding="utf-8")
    proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
                          cwd=tmp_path, env=env, capture_output=True, text=True,
                          check=False, timeout=120)  # fmt: skip
    args: list[str] = json.loads((tmp_path / "args.json").read_text(encoding="utf-8"))
    return proc, args


def test_the_default_leaves_the_threshold_to_the_policy(tmp_path: Path) -> None:
    proc, args = _run(tmp_path, {"base": "origin/main", "head": "pr-head"})
    assert proc.returncode == 0, proc.stderr
    assert args[0] == "check"
    assert "--review-below" not in args


def test_an_explicit_threshold_is_passed_on(tmp_path: Path) -> None:
    proc, args = _run(tmp_path, {"base": "origin/main", "head": "pr-head", "review-below": "90"})
    assert proc.returncode == 0, proc.stderr
    assert args[args.index("--review-below") + 1] == "90"
    assert args.count("--review-below") == 1


def test_the_input_default_is_empty() -> None:
    assert _action()["inputs"]["review-below"].get("default", "") == ""


def test_the_other_arguments_are_unchanged(tmp_path: Path) -> None:
    inputs = {"base": "origin/main", "head": "pr-head", "policy-ref": "trusted",
              "fail-on": "review"}  # fmt: skip
    proc, args = _run(tmp_path, inputs)
    assert proc.returncode == 0, proc.stderr
    assert args == ["check", "--base", "origin/main", "--head", "pr-head", "--fail-on", "review",
                    "--policy-ref", "trusted", "--comment-pr", "7", "--json"]  # fmt: skip
    output = (tmp_path / "output.txt").read_text(encoding="utf-8")
    assert "gate=pass\n" in output and "score=100\n" in output


def test_the_step_still_exits_with_forge_check_status(tmp_path: Path) -> None:
    proc, args = _run(tmp_path, {"base": "origin/main", "head": "pr-head"}, exit_code=1)
    assert proc.returncode == 1
    assert "--review-below" not in args
