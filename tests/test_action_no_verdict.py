"""The composite action's compliance step when ``forge check`` ends without a verdict.

The step's shell is run as GitHub runs it (``bash --noprofile --norc -eo pipefail``), with a
stand-in ``forge`` that prints a chosen stdout and exits with a chosen status.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import forge
from forge.compliance import Verdict

ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def _step_script() -> str:
    """The ``run:`` script of the action's ``id: forge`` step, dedented."""
    text = (ROOT / "action.yml").read_text(encoding="utf-8")
    step = text[text.index("id: forge") :]
    match = re.search(r"\n      run: \|\n((?:        .*\n|\n)+)", step)
    assert match is not None
    return "\n".join(line[8:] for line in match.group(1).splitlines()) + "\n"


def _verdict_json(gate: str, score: int) -> str:
    verdict = Verdict(
        base="b" * 40,
        head="h" * 40,
        policy_revision="b" * 40,
        score=score,
        gate=gate,  # type: ignore[arg-type]
        reasons=[f"gate {gate}"],
        incomplete_evidence=[],
        languages=[],
        standards_sources={},
        fingerprint="f" * 16,
    )
    return verdict.model_dump_json(indent=2)


def _run_step(tmp_path: Path, stdout: str, status: int) -> tuple[int, str, str, str]:
    """Run the step with a stand-in forge; returns (exit, stderr, summary, outputs)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "fake-stdout").write_text(stdout, encoding="utf-8")
    fake = bin_dir / "forge"
    fake.write_text(
        f'#!/bin/sh\ncat "$FAKE_STDOUT"\necho "forge: stand-in message" >&2\nexit {status}\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    (bin_dir / "python").symlink_to(sys.executable)
    script = tmp_path / "step.sh"
    script.write_text(_step_script(), encoding="utf-8")
    summary = tmp_path / "summary.md"
    outputs = tmp_path / "outputs.txt"
    summary.write_text("", encoding="utf-8")
    outputs.write_text("", encoding="utf-8")
    src = str(Path(forge.__file__).resolve().parents[1])
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "PYTHONPATH": os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH")) if p),
        "FAKE_STDOUT": str(tmp_path / "fake-stdout"),
        "GITHUB_STEP_SUMMARY": str(summary),
        "GITHUB_OUTPUT": str(outputs),
        "FORGE_BASE": "b" * 40,
        "FORGE_HEAD": "h" * 40,
        "FORGE_FAIL_ON": "block",
        "FORGE_POLICY_REF": "",
        "FORGE_REVIEW_BELOW": "80",
        "FORGE_COMMENT": "false",
        "FORGE_PR": "",
    }
    assert BASH is not None
    proc = subprocess.run(
        [BASH, "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return (
        proc.returncode,
        proc.stderr,
        summary.read_text(encoding="utf-8"),
        outputs.read_text(encoding="utf-8"),
    )


@pytest.mark.parametrize("stdout", ["", "not json\n"], ids=["empty", "not-json"])
def test_no_verdict_keeps_forge_exit_status(tmp_path: Path, stdout: str) -> None:
    code, stderr, summary, outputs = _run_step(tmp_path, stdout, 2)
    assert code == 2
    assert "Traceback" not in stderr
    assert "forge: stand-in message" in stderr
    assert "exited with status 2 without a verdict" in summary
    assert "gate=" not in outputs


def test_no_verdict_fails_even_if_forge_exited_zero(tmp_path: Path) -> None:
    code, _, summary, outputs = _run_step(tmp_path, "", 0)
    assert code != 0
    assert "without a verdict" in summary
    assert "gate=" not in outputs


@pytest.mark.parametrize(("gate", "status"), [("pass", 0), ("review", 0), ("block", 1)])
def test_verdict_is_summarised_and_status_kept(tmp_path: Path, gate: str, status: int) -> None:
    code, stderr, summary, outputs = _run_step(tmp_path, _verdict_json(gate, 42), status)
    assert code == status
    assert "Traceback" not in stderr
    assert "Forge · Compliance 42/100" in summary
    assert f"gate={gate}\n" in outputs
    assert "score=42\n" in outputs
