"""The ISO 26262-8 / ASPICE evidence map: every field it names exists, and the doc matches."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from forge import cli, meter, netiso, qualify, safety_evidence
from forge.safety_evidence import Item

DOC = Path(__file__).resolve().parents[1] / "docs" / "safety-evidence.md"


def _report(tmp_path: Path, *, with_sandbox: bool = True) -> Path:
    sandbox = netiso.SandboxRecord(method="userns", tests_network="none",
                                   setup_network="none", loopback="private")  # fmt: skip
    case = qualify.CaseResult(
        id="c1", set="regression", passed=False, reasons=["hidden tests failed"],
        changed_files=["src/a.py"], agent_exit=0, check_exit=1,
        check_sandbox=sandbox if with_sandbox else None, gate="block",
        patch_sha256="a" * 64, effort=meter.Effort(seconds=3.0, requests=2),
    )  # fmt: skip
    sets, effort, medians = qualify.summarize([case])
    report = qualify.Report(
        agent=qualify.AgentSpec(name="local", version="1", command="true"),
        suite={"name": "s", "version": 1, "fingerprint": "f" * 64}, isolation="user",
        started="2026-12-30T00:00:00Z", cases=[case], sets=sets, effort=effort,
        scorecard_medians=medians, thresholds=qualify.Thresholds(), qualified=False,
        reasons=["regression 0/1"],
    ).seal()  # fmt: skip
    path = tmp_path / "report.json"
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return path


def test_every_mapped_field_exists_in_the_record_models() -> None:
    assert safety_evidence.unresolved() == []


def test_a_renamed_field_is_caught() -> None:
    item = Item("X", "s", "t", "a", ("case.patch_sha1",))
    assert safety_evidence.unresolved((item,)) == ["X: case.patch_sha1"]
    assert not safety_evidence.resolves("nowhere.field")
    assert safety_evidence.resolves("case.check_sandbox.method")  # through Optional
    assert safety_evidence.resolves("report.cases.provenance.label")  # through list


def test_missing_items_name_no_fields_and_say_why() -> None:
    with pytest.raises(ValueError, match="names no fields"):
        Item("X", "s", "t", "a", ("case.passed",), "missing", "why")
    with pytest.raises(ValueError, match="names no fields"):
        Item("X", "s", "t", "a")
    with pytest.raises(ValueError, match="say why"):
        Item("X", "s", "t", "a", ("case.passed",), "partial")


def test_ids_are_unique_and_both_standards_are_covered() -> None:
    ids = [i.id for i in safety_evidence.ITEMS]
    assert len(ids) == len(set(ids))
    assert {i.standard for i in safety_evidence.ITEMS} == {
        safety_evidence.ISO,
        safety_evidence.ASPICE,
    }
    counts = safety_evidence.mapping()["counts"]
    assert sum(counts.values()) == len(ids) and counts["missing"] > 0


def test_the_doc_table_is_what_the_command_prints() -> None:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(r"<!-- safety-evidence:begin[^>]*-->\n(.*)<!-- safety-evidence:end -->",
                      text, re.S)  # fmt: skip
    assert match, "markers missing from docs/safety-evidence.md"
    assert match.group(1) == safety_evidence.markdown()


def test_coverage_reads_a_sealed_report(tmp_path: Path) -> None:
    result = safety_evidence.coverage(_report(tmp_path))
    items = {r["id"]: r for r in result["items"]}
    assert result["agent"] == "local 1"
    assert items["T9"]["empty"] == []  # reasons, changed files and patch hash all filled
    assert items["T1"]["fields"]["entry.identity.version"] == "registry"
    assert items["T4"]["fields"] == {}  # missing: nothing to look for
    # No vendor or model given: the report has empty fields where a real run fills them.
    assert "report.agent.version" not in items["T1"]["empty"]


def test_coverage_flags_fields_a_report_left_empty(tmp_path: Path) -> None:
    result = safety_evidence.coverage(_report(tmp_path, with_sandbox=False))
    items = {r["id"]: r for r in result["items"]}
    assert "sandbox.method" in items["T2"]["empty"]
    assert "case.check_sandbox" in items["A2"]["empty"]


def test_a_tampered_report_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _report(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["qualified"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="fingerprint"):
        safety_evidence.coverage(path)
    assert cli.main(["safety-evidence", "--report", str(path)]) == 2
    assert "fingerprint" in capsys.readouterr().err


def test_cli_prints_markdown_and_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["safety-evidence"]) == 0
    assert capsys.readouterr().out == safety_evidence.markdown()
    assert cli.main(["safety-evidence", "--format", "json", "--report",
                     str(_report(tmp_path))]) == 0  # fmt: skip
    out = json.loads(capsys.readouterr().out)
    assert out["coverage"]["agent"] == "local 1"
    assert [i["id"] for i in out["items"]] == [i.id for i in safety_evidence.ITEMS]
    assert cli.main(["safety-evidence", "--report", str(_report(tmp_path))]) == 0
    assert "| This report |" in capsys.readouterr().out


def test_output_is_deterministic(tmp_path: Path) -> None:
    path = _report(tmp_path)
    first = safety_evidence.markdown(safety_evidence.coverage(path))
    assert first == safety_evidence.markdown(safety_evidence.coverage(path))
