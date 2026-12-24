"""Test bypass: ``|| :`` (the shell's no-op) after a test command ignores its failure."""

from __future__ import annotations

from pathlib import Path

import pytest

from forge import bypass, compliance
from tests.test_compliance import _commit, _repo

WORKFLOW = ".github/workflows/ci.yml"
CI = """name: ci
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - run: {step}
"""


def _detect(tmp_path: Path, before: str, after: str) -> list[str]:
    roots = []
    for name, step in (("base", before), ("head", after)):
        root = tmp_path / name
        (root / WORKFLOW).parent.mkdir(parents=True)
        (root / WORKFLOW).write_text(CI.format(step=step), encoding="utf-8")
        roots.append(root)
    return [f.code for f in bypass.detect(roots[0], roots[1], [WORKFLOW], [])]


@pytest.mark.parametrize(
    "step",
    [
        "pytest -q || :",
        "'pytest -q || :'",
        "(pytest -q || :) && echo done",
        "pytest -q || :; echo done",
        "go test ./...||:",
    ],
)
def test_noop_after_a_test_command_ignores_failures(tmp_path: Path, step: str) -> None:
    before = "go test ./..." if step.startswith("go") else "pytest -q"
    assert _detect(tmp_path, before, step) == ["ci-test-ignored"]


@pytest.mark.parametrize(
    "step",
    ["pytest -q || exit 1", "pytest -q || ./report-failure.sh", "pytest -q --tb=short"],
)
def test_a_failure_that_still_fails_is_not_flagged(tmp_path: Path, step: str) -> None:
    assert _detect(tmp_path, "pytest -q", step) == []


def test_a_noop_already_at_the_base_is_not_new(tmp_path: Path) -> None:
    assert _detect(tmp_path, "pytest -q || :", "pytest -q -x || :") == []


def test_noop_bypass_blocks_the_compliance_gate(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {WORKFLOW: CI.format(step="pytest -q")}, "base")
    head = _commit(repo, {WORKFLOW: CI.format(step="pytest -q || :")}, "ignore failures")
    verdict = compliance.check(repo, base, head)
    assert [s.finding.code for s in verdict.test_bypass] == ["ci-test-ignored"]
    assert verdict.gate == "block"
    assert verdict.score == 60
