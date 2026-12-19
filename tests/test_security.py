"""Security: SARIF findings on the lines a PR added, from any scanner."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, report, sarif, scorecard
from tests.test_compliance import _commit, _repo

BASE = "def handler(req):\n    return 'ok'\n"
HEAD = "import os\n\n\ndef handler(req):\n    os.system(req.args['cmd'])\n    return 'ok'\n"


def _sarif(tmp_path: Path, name: str, tool: str, results: list[dict[str, Any]],
           rules: list[dict[str, Any]] | None = None) -> Path:  # fmt: skip
    doc = {
        "version": "2.1.0",
        "runs": [{"tool": {"driver": {"name": tool, "rules": rules or []}}, "results": results}],
    }
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _result(rule: str, uri: str, line: int, level: str | None = None,
            severity: float | None = None) -> dict[str, Any]:  # fmt: skip
    res: dict[str, Any] = {"ruleId": rule, "message": {"text": f"{rule} found"},
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": uri},
                                            "region": {"startLine": line}}}]}  # fmt: skip
    if level:
        res["level"] = level
    if severity is not None:
        res["properties"] = {"security-severity": str(severity)}
    return res


@pytest.fixture
def pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"app/views.py": BASE, "requirements.txt": "flask==2.0\n"}, "base")
    head = _commit(repo, {"app/views.py": HEAD}, "head")
    return repo, base, head


def _score(repo: Path, base: str, head: str, monkeypatch: pytest.MonkeyPatch,
           *reports: Path) -> Any:  # fmt: skip
    import os

    monkeypatch.setenv("FORGE_SARIF", os.pathsep.join(str(p) for p in reports))
    return scorecard.score(repo, base, head, only=["security"]).dimension("security")


def test_new_findings_score_and_gate(pr: tuple[Path, str, str], tmp_path: Path,
                                     monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    repo, base, head = pr
    codeql = _sarif(tmp_path, "codeql.sarif", "CodeQL",
                    [_result("py/command-line-injection", "app/views.py", 5)],
                    [{"id": "py/command-line-injection",
                      "properties": {"security-severity": "9.8"}}])  # fmt: skip
    semgrep = _sarif(tmp_path, "semgrep.sarif", "Semgrep", [
        _result("os-system", "file:///work/repo/app/views.py", 5, level="warning"),
        _result("style", "./app/views.py", 1, level="note"),
        _result("old", "app/views.py", 6, level="error"),  # line 6 is `return 'ok'`, unchanged
    ])  # fmt: skip
    osv = _sarif(tmp_path, "osv.sarif", "osv-scanner",
                 [_result("GHSA-x", "requirements.txt", 1, severity=7.5)])  # fmt: skip

    d = _score(repo, base, head, monkeypatch, codeql, semgrep, osv)
    by = {s.id: s.raw for s in d.signals}
    assert by == {"critical": 1.0, "high": 0.0, "medium": 1.0, "low": 1.0}
    assert d.score == 40 + 10 + 2
    assert d.gate == "block"
    assert d.extra["pre_existing"] == 2  # the unchanged line and the untouched lockfile
    assert d.extra["tools"] == ["CodeQL", "Semgrep", "osv-scanner"]
    assert set(d.extra["sarif_sha256"]) == {"codeql.sarif", "semgrep.sarif", "osv.sarif"}


def test_medium_only_goes_to_review_and_clean_is_zero(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = pr
    medium = _sarif(tmp_path, "m.sarif", "Semgrep", [_result("r", "app/views.py", 1, "warning")])
    d = _score(repo, base, head, monkeypatch, medium)
    assert (d.score, d.gate) == (10, "review")
    clean = _sarif(tmp_path, "c.sarif", "Semgrep", [])
    d = _score(repo, base, head, monkeypatch, clean)
    assert (d.score, d.gate) == (0, "pass")


def test_no_or_bad_evidence_is_not_measured(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = pr
    monkeypatch.delenv("FORGE_SARIF", raising=False)
    d = scorecard.score(repo, base, head, only=["security"]).dimension("security")
    assert d is not None and d.score is None and d.gate == "pass"
    assert "no SARIF evidence" in d.incomplete[0]
    bad = tmp_path / "bad.sarif"
    bad.write_text("{not json", encoding="utf-8")
    d = _score(repo, base, head, monkeypatch, bad, tmp_path / "missing.sarif")
    assert d.score is None and d.gate == "block"
    assert any("can't be read" in i for i in d.incomplete)
    assert any("missing" in i for i in d.incomplete)


def test_the_report_is_part_of_the_fingerprint(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    repo, base, head = pr
    a = _sarif(tmp_path, "a.sarif", "Semgrep", [])
    b = _sarif(tmp_path, "b.sarif", "Semgrep", [_result("r", "app/views.py", 99, "note")])
    monkeypatch.setenv("FORGE_SARIF", str(a))
    first = scorecard.score(repo, base, head, only=["security"]).fingerprint
    assert first == scorecard.score(repo, base, head, only=["security"]).fingerprint
    monkeypatch.setenv("FORGE_SARIF", os.pathsep.join([str(a), str(b)]))
    assert first != scorecard.score(repo, base, head, only=["security"]).fingerprint


def test_advisory_findings_are_shown_but_never_scored(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    repo, base, head = pr
    monkeypatch.delenv("FORGE_SARIF", raising=False)
    llm = _sarif(tmp_path, "llm.sarif", "LLM reviewer",
                 [_result("logic", "app/views.py", 5, "error")])  # fmt: skip
    args = ["score", "--repo", str(repo), "--base", base, "--head", head, "--only", "security"]
    assert cli.main([*args, "--advisory", str(llm), "--json"]) == 0
    plain = json.loads(capsys.readouterr().out)
    assert cli.main([*args, "--json"]) == 0
    assert plain["fingerprint"] == json.loads(capsys.readouterr().out)["fingerprint"]
    text = report.advisory_markdown([llm, tmp_path / "nope.sarif"])
    assert "LLM reviewer" in text and "not scored" in text and "could not read" in text


def test_sarif_paths() -> None:
    assert sarif.match_path("/abs/work/app/views.py", ["app/views.py", "views.py"]) == (
        "app/views.py"
    )
    assert sarif.match_path("other.py", ["app/views.py"]) is None
