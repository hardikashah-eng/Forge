"""`forge explain` and the MCP `explain_score` take the evidence `forge score` was given.

Without it the explanation scored a different input from the scorecard: Compliance came
out 100 with no test-failed finding for a PR the scorecard charged and blocked for a
failing test, and Security came out "not measured" for a PR its SARIF reports blocked.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

import pytest

from forge import cli, mcp_server, scorecard, testrun
from tests.test_compliance import _commit, _repo
from tests.test_security import BASE as VIEWS_BASE
from tests.test_security import HEAD as VIEWS_HEAD
from tests.test_security import _result, _sarif

CALC_BASE = "def add(a, b):\n    return a + b\n"
CALC_HEAD = "def add(a, b):\n    return a - b\n"
CALC_TEST = "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"


def _run(tree: Literal["base", "head"], outcome: testrun.Outcome) -> testrun.Run:
    return testrun.Run(
        language="python", tree=tree, tool="pytest", commands=[], isolation="user", ran=True,
        exit_code=0 if outcome == "passed" else 1, trusted_tests=["test_add"],
        results=[testrun.TestOutcome(name="test_add", outcome=outcome)],
    )  # fmt: skip


@pytest.fixture
def failing_pr(tmp_path: Path) -> tuple[Path, str, str, Path]:
    """A PR that breaks `add`, with sealed evidence: test_add passes at base, fails at head."""
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/calc.py": CALC_BASE, "tests/test_calc.py": CALC_TEST}, "base")
    head = _commit(repo, {"src/calc.py": CALC_HEAD}, "head")
    runs = [_run("base", "passed"), _run("head", "failed")]
    evidence = testrun.Evidence(base=base, head=head, policy_revision=base, runs=runs).seal()
    path = tmp_path / "evidence.json"
    path.write_text(evidence.model_dump_json(indent=2), encoding="utf-8")
    return repo, base, head, path


def _scored(argv: list[str], dimension: str, capsys: pytest.CaptureFixture[str]) -> Any:
    cli.main(["score", *argv, "--only", dimension, "--json"])
    card = json.loads(capsys.readouterr().out)
    return next(d for d in card["dimensions"] if d["id"] == dimension)


def _explained(argv: list[str], dimension: str, capsys: pytest.CaptureFixture[str]) -> str:
    assert cli.main(["explain", dimension, *argv]) == 0
    return capsys.readouterr().out


def _heading_score(text: str, title: str) -> int:
    match = re.search(rf"^## {title}: (\d+)", text, re.MULTILINE)
    assert match, text
    return int(match[1])


def test_explain_compliance_reads_the_test_evidence(
    failing_pr: tuple[Path, str, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head, evidence = failing_pr
    args = ["--repo", str(repo), "--base", base, "--head", head, "--test-evidence", str(evidence)]
    scored = _scored(args, "compliance", capsys)
    assert any("test-failed" in i["message"] for i in scored["items"])

    text = _explained(args, "compliance", capsys)
    assert _heading_score(text, "Compliance") == scored["score"]
    assert "test-failed" in text
    assert "1 test(s) fail" in text


def test_explain_without_evidence_still_explains_without_it(
    failing_pr: tuple[Path, str, str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head, _ = failing_pr
    text = _explained(["--repo", str(repo), "--base", base, "--head", head], "compliance", capsys)
    assert "test-failed" not in text


def test_explain_security_reads_the_sarif_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FORGE_SARIF", "")  # restored after the test; the CLI sets it
    repo = _repo(tmp_path)
    base = _commit(repo, {"app/views.py": VIEWS_BASE, "requirements.txt": "flask==2.0\n"}, "b")
    head = _commit(repo, {"app/views.py": VIEWS_HEAD}, "head")
    finding = _result("py/command-line-injection", "app/views.py", 5, severity=9.8)
    report = _sarif(tmp_path, "codeql.sarif", "CodeQL", [finding])
    args = ["--repo", str(repo), "--base", base, "--head", head, "--sarif", str(report)]
    scored = _scored(args, "security", capsys)
    assert scored["score"] is not None and scored["gate"] == "block"

    text = _explained(args, "security", capsys)
    assert _heading_score(text, "Security") == scored["score"]
    assert "py/command-line-injection" in text


def test_explain_passes_allow_exec_through(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Stop(Exception):
        pass

    def fake_score(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        raise Stop

    monkeypatch.setattr(scorecard, "score", fake_score)
    with pytest.raises(Stop):
        cli.main(["explain", "compliance", "--base", "main", "--allow-exec"])
    assert seen["allow_exec"] is True
    assert seen["test_evidence"] is None


def test_mcp_explain_score_reads_the_test_evidence(
    failing_pr: tuple[Path, str, str, Path],
) -> None:
    repo, base, head, evidence = failing_pr
    scored = mcp_server.score_pr(
        str(repo), base, head, only=["compliance"], test_evidence_path=str(evidence)
    )["scorecard"]["dimensions"][0]
    explained = mcp_server.explain_score(
        str(repo), "compliance", base, head, test_evidence_path=str(evidence)
    )["result"]
    assert explained["score"] == scored["score"]
    assert explained["gate"] == scored["gate"]
    assert [i["message"] for i in explained["items"]] == [i["message"] for i in scored["items"]]
    assert any("test-failed" in i["message"] for i in explained["items"])
