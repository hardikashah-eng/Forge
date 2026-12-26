"""Exercise the actual action against an unrelated toy git repository."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_action_no_verdict import BASH, _step_script
from tests.test_compliance import _commit, _repo

pytestmark = pytest.mark.skipif(
    BASH is None or shutil.which("forge") is None, reason="needs bash and installed forge CLI"
)


def _run(repo: Path, base: str, head: str) -> tuple[int, str, str, str]:
    summary = repo.parent / "consumer-summary.md"
    outputs = repo.parent / "consumer-outputs.txt"
    summary.write_text("")
    outputs.write_text("")
    script = repo.parent / "step.sh"
    script.write_text(_step_script(), encoding="utf-8")
    env = {
        **os.environ,
        "GITHUB_STEP_SUMMARY": str(summary),
        "GITHUB_OUTPUT": str(outputs),
        "FORGE_BASE": base,
        "FORGE_HEAD": head,
        "FORGE_FAIL_ON": "block",
        "FORGE_POLICY_REF": "",
        "FORGE_REVIEW_BELOW": "80",
        "FORGE_COMMENT": "false",
        "FORGE_PR": "",
    }
    assert BASH is not None
    result = subprocess.run(
        [BASH, "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return result.returncode, result.stderr, summary.read_text(), outputs.read_text()


@pytest.mark.parametrize("head", ["", "unknown-consumer-ref"])
def test_real_invalid_revision_has_no_verdict(tmp_path: Path, head: str) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"calc.py": "def value() -> int:\n    return 1\n"}, "base")
    code, stderr, summary, outputs = _run(repo, base, head)
    assert code == 2
    assert "without a verdict" in summary
    assert "Traceback" not in stderr
    assert "gate=" not in outputs


def test_real_composite_passes_clean_change_and_blocks_defect(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"calc.py": "def value() -> int:\n    return 1\n"}, "base")
    good = _commit(repo, {"calc.py": "def value() -> int:\n    return 2\n"}, "good")
    code, _, summary, outputs = _run(repo, base, good)
    assert code == 0
    assert "gate=pass" in outputs
    assert "Compliance" in summary
    card = json.loads((repo / "forge-verdict.json").read_text())
    assert card["head"] == good
    bad = _commit(
        repo, {"calc.py": "def value(expr: str) -> object:\n    return eval(expr)\n"}, "bad"
    )
    code, _, summary, outputs = _run(repo, base, bad)
    assert code == 1 and "gate=block" in outputs
    assert "without a verdict" not in summary


def test_workflow_can_prove_candidate_before_merge() -> None:
    import yaml

    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/marketplace-consumer.yml"
    config = yaml.safe_load(workflow.read_text())
    assert "pull_request" in config["on"] and "workflow_dispatch" in config["on"]
    assert config["permissions"] == {"contents": "read"}
    assert any(step.get("uses") == "./forge-source" for step in config["jobs"]["consumer"]["steps"])
    assert all(
        "continue-on-error" not in step for job in config["jobs"].values() for step in job["steps"]
    )
    assert config["env"]["CANDIDATE_SHA"] == (
        "${{ github.event.pull_request.head.sha || github.sha }}"
    )
    for job in config["jobs"].values():
        checkout = job["steps"][0]
        assert checkout["with"]["ref"] == "${{ env.CANDIDATE_SHA }}"
        assert checkout["with"]["persist-credentials"] is False
