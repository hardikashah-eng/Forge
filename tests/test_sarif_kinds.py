"""SARIF results whose ``kind`` says the rule found no problem (SARIF 2.1.0 §3.27.9) are not
findings: they don't score, don't gate and aren't listed."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from forge import report, sarif, scorecard
from tests.test_compliance import _commit, _repo

BASE = "def handler(req):\n    return 'ok'\n"
HEAD = "import os\n\n\ndef handler(req):\n    os.system(req.args['cmd'])\n    return 'ok'\n"
ADDED = 5  # the os.system line


def _result(rule: str, line: int, kind: Any = None, level: str | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "ruleId": rule,
        "message": {"text": f"{rule} result"},
        "locations": [
            {
                "physicalLocation": {
                    "artifactLocation": {"uri": "app/views.py"},
                    "region": {"startLine": line},
                }
            }
        ],
    }
    if kind is not None:
        res["kind"] = kind
    if level is not None:
        res["level"] = level
    return res


def _sarif(tmp_path: Path, results: list[dict[str, Any]], rules: list[dict[str, Any]]) -> Path:
    doc = {
        "version": "2.1.0",
        "runs": [{"tool": {"driver": {"name": "Scanner", "rules": rules}}, "results": results}],
    }
    path = tmp_path / "scan.sarif"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


CRITICAL = "py/command-line-injection"
CRITICAL_RULE: dict[str, Any] = {"id": CRITICAL, "properties": {"security-severity": "9.8"}}


@pytest.fixture
def pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"app/views.py": BASE}, "base")
    head = _commit(repo, {"app/views.py": HEAD}, "head")
    return repo, base, head


def _score(pr: tuple[Path, str, str], report_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    repo, base, head = pr
    monkeypatch.setenv("FORGE_SARIF", os.pathsep.join([str(report_path)]))
    return scorecard.score(repo, base, head, only=["security"]).dimension("security")


@pytest.mark.parametrize("kind", ["pass", "notApplicable", "informational"])
def test_no_problem_kinds_are_not_loaded(tmp_path: Path, kind: str) -> None:
    path = _sarif(tmp_path, [_result("R1", ADDED, kind=kind)], [{"id": "R1"}])
    assert sarif.load(path) == []
    assert sarif._finding("Scanner", _result("R1", ADDED, kind=kind), {}) is None


@pytest.mark.parametrize("kind", [None, "fail", "review", "open", "FAIL", "unknownKind", 3, {}])
def test_other_kinds_stay_findings(tmp_path: Path, kind: Any) -> None:
    # Absent means "fail"; review and open may be problems; anything Forge doesn't know
    # (wrong case, a number, an object) is kept rather than dropped.
    path = _sarif(tmp_path, [_result("R1", ADDED, kind=kind)], [{"id": "R1"}])
    assert [f.rule for f in sarif.load(path)] == ["R1"]


def test_passing_check_with_no_level_does_not_review(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # BinSkim-style: one result per rule evaluated, most of them "pass" with no level.
    # Without a level a result defaults to warning (medium), which used to send the PR to
    # review with a score of 10 for a check that passed.
    path = _sarif(tmp_path, [_result("BA2008", ADDED, kind="pass")], [{"id": "BA2008"}])
    d = _score(pr, path, monkeypatch)
    assert d.score == 0
    assert d.gate == "pass"
    assert d.items == []
    assert d.extra["pre_existing"] == 0


def test_passing_check_of_a_critical_rule_does_not_block(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The rule's security-severity is 9.8, but the result says the rule passed here.
    results = [
        _result(CRITICAL, ADDED, kind="pass"),
        _result(CRITICAL, ADDED, kind="notApplicable"),
        _result(CRITICAL, 1, kind="informational"),
    ]
    d = _score(pr, _sarif(tmp_path, results, [CRITICAL_RULE]), monkeypatch)
    assert d.score == 0
    assert d.gate == "pass"
    assert d.reasons == []


def test_failures_still_count_beside_passes(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = [
        _result(CRITICAL, ADDED, kind="pass"),
        _result(CRITICAL, ADDED, kind="fail"),
        _result("R2", ADDED),  # no kind: a failure
        _result("R3", ADDED, kind="review", level="note"),
    ]
    rules = [CRITICAL_RULE, {"id": "R2"}, {"id": "R3"}]
    d = _score(pr, _sarif(tmp_path, results, rules), monkeypatch)
    by = {s.id: s.raw for s in d.signals}
    assert by == {"critical": 1.0, "high": 0.0, "medium": 1.0, "low": 1.0}
    assert d.score == 40 + 10 + 2
    assert d.gate == "block"
    assert len(d.items) == 3


def test_advisory_table_leaves_out_passing_checks(tmp_path: Path) -> None:
    results = [_result("BA2008", ADDED, kind="pass"), _result("R2", ADDED, kind="fail")]
    text = report.advisory_markdown([_sarif(tmp_path, results, [{"id": "BA2008"}])])
    assert "Advisory findings (not scored, not in the fingerprint): 1<" in text
    assert "BA2008" not in text
    assert "R2" in text
