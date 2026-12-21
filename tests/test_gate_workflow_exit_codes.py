"""The gate workflow reads forge's exit codes as forge means them: 1 is a "no" about the PR
(a locked spec was edited, an agent isn't allowed), anything else is the gate's own setup.

Each test runs the real ``run:`` script of a step in ``forge-gate.yml`` under ``bash -e`` (the
shell GitHub uses), with a stand-in ``forge`` on PATH that exits with the code under test.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOW = Path(".github/workflows/forge-gate.yml")

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")

# Exits with $FAKE_<SUBCOMMAND> and writes what the real command would.
FAKE_FORGE = """#!/bin/sh
case "$1 $2" in
  "spec verify")
    echo "forge: spec verify output"
    exit "${FAKE_SPEC:-0}" ;;
  "score "*)
    if [ "${FAKE_SCORE:-0}" = 0 ]; then
      echo "## Scorecard" >> out/scorecard.md
      echo '{"gate": "pass"}'
    fi
    exit "${FAKE_SCORE:-0}" ;;
  "registry verify")
    exit "${FAKE_VERIFY:-0}" ;;
  "agent check")
    if [ "${FAKE_CHECK:-0}" -le 1 ]; then
      echo '{"login": "bot", "allowed": false, "gate": "block", "message": "not onboarded"}'
    fi
    exit "${FAKE_CHECK:-0}" ;;
esac
echo "unexpected forge call: $*" >&2
exit 99
"""

FAKE_GIT = """#!/bin/sh
case "$1" in
  clone) mkdir -p registry ;;
esac
exit 0
"""


def _step(name: str) -> str:
    flow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for job in flow["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == name:
                script = str(step["run"])
                assert "${{" not in script  # inputs come through env, never the script
                return script
    raise AssertionError(f"no step named {name!r} in {WORKFLOW}")


def _run(tmp_path: Path, name: str, **fake: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool, text in (("forge", FAKE_FORGE), ("git", FAKE_GIT)):
        (bin_dir / tool).write_text(text, encoding="utf-8")
        (bin_dir / tool).chmod(0o755)
    (bin_dir / "python").symlink_to(sys.executable)
    (tmp_path / "out").mkdir(exist_ok=True)
    script = tmp_path / "step.sh"
    script.write_text(_step(name), encoding="utf-8")
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        "BASE_REF": "main",
        "AUTHOR": "bot",
        "AUTHOR_TYPE": "Bot",
        "REGISTRY": "owner/registry",
        "REGISTRY_TOKEN": "",
        **{f"FAKE_{k.upper()}": v for k, v in fake.items()},
    }
    return subprocess.run(
        ["bash", "-e", str(script)], cwd=tmp_path, env=env, capture_output=True, text=True
    )


def _card(tmp_path: Path) -> dict[str, Any]:
    card: dict[str, Any] = json.loads((tmp_path / "out" / "scorecard.json").read_text())
    return card


SCORE = "Score every dimension"
REGISTRY = "Check the agent registry"


def test_unchanged_specs_leave_the_scores_alone(tmp_path: Path) -> None:
    done = _run(tmp_path, SCORE, spec="0")
    assert done.returncode == 0, done.stderr
    assert _card(tmp_path)["gate"] == "pass"
    assert "Blocked" not in (tmp_path / "out" / "scorecard.md").read_text()


def test_exit_1_is_a_locked_spec_edit(tmp_path: Path) -> None:
    done = _run(tmp_path, SCORE, spec="1")
    assert done.returncode == 0, done.stderr
    assert _card(tmp_path)["gate"] == "block"
    text = (tmp_path / "out" / "scorecard.md").read_text()
    assert "**Blocked:** this PR edits a locked scoring spec." in text
    assert "misconfiguration" not in text


@pytest.mark.parametrize("code", ["2", "127"])
def test_any_other_exit_is_a_gate_misconfiguration_that_blocks(tmp_path: Path, code: str) -> None:
    done = _run(tmp_path, SCORE, spec=code)
    assert done.returncode == 0, done.stderr
    assert _card(tmp_path)["gate"] == "block"
    text = (tmp_path / "out" / "scorecard.md").read_text()
    assert "edits a locked scoring spec" not in text
    assert f"could not check the locked scoring specs (forge spec verify exited {code})" in text
    assert "misconfiguration of the gate" in text
    assert "misconfiguration of the gate" in (tmp_path / "summary.md").read_text()
    assert "::error title=Forge gate misconfigured::" in done.stdout


def test_a_missing_scorecard_still_gets_the_message_and_fails_the_step(tmp_path: Path) -> None:
    # A base the checkout lacks breaks forge score too: no scorecard to rewrite.
    done = _run(tmp_path, SCORE, spec="2", score="2")
    assert done.returncode == 2
    assert "misconfiguration of the gate" in (tmp_path / "summary.md").read_text()
    assert (tmp_path / "out" / "scorecard.json").read_text() == ""


def _agent(tmp_path: Path) -> dict[str, Any]:
    agent: dict[str, Any] = json.loads((tmp_path / "out" / "agent.json").read_text())
    return agent


def test_an_agent_that_isnt_allowed_is_recorded_not_lost(tmp_path: Path) -> None:
    # forge agent check exits 1 for "not allowed"; under bash -e that used to end the step
    # before out/agent.json was written, so the report said the registry was unreachable.
    done = _run(tmp_path, REGISTRY, check="1")
    assert done.returncode == 0, done.stderr
    assert _agent(tmp_path) == {
        "login": "bot", "allowed": False, "gate": "block", "message": "not onboarded"
    }  # fmt: skip


def test_an_agent_check_input_error_blocks(tmp_path: Path) -> None:
    done = _run(tmp_path, REGISTRY, check="2")
    assert done.returncode == 0, done.stderr
    agent = _agent(tmp_path)
    assert (agent["allowed"], agent["message"]) == (False, "the agent registry check failed")


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("1", "the agent registry failed verification"),
        ("2", "the agent registry could not be read (forge registry verify exited 2)"),
    ],
)
def test_registry_verify_says_which_way_it_failed(tmp_path: Path, code: str, message: str) -> None:
    done = _run(tmp_path, REGISTRY, verify=code)
    assert done.returncode == 0, done.stderr
    agent = _agent(tmp_path)
    assert (agent["allowed"], agent["gate"], agent["message"]) == (False, "block", message)
