"""Synthetic acceptance tests for Farm controllers and evidence ingestion."""

import asyncio
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from forge.drive_live import Capture, Probe, capture
from forge.farm_triage import Coverage, batch, normalize
from forge.field_regression import Incident, check_replay, gaps, generate
from forge.hil import Policy, Pool, plan, transition
from forge.hil_watch import init, local, remote

ROOT = Path(__file__).resolve().parents[1] / "examples" / "hil"
CASE = ROOT / "inbox" / "turn.json"


def pool() -> Pool:
    return Pool.model_validate_json((ROOT / "pool.json").read_bytes())


def test_recovery() -> None:
    p = pool()
    updated, d = transition(p, 1000, Policy(backlog=1))
    assert [a.kind for a in d.actions] == ["drain", "activate", "retry"]
    assert updated.jobs[0].target == "good"
    assert updated.jobs[1].state == "failed"
    assert updated.benches[0].running
    assert updated.revision == 2
    assert not plan(updated, 1000, Policy(backlog=1)).actions
    updated.benches[0].running = False
    assert plan(updated, 1001, Policy()).actions[0].kind == "quarantine"
    assert not plan(updated, 1031, Policy()).actions


def test_recovery_requires_retest() -> None:
    p = pool()
    bench = p.benches[0]
    bench.running = False
    bench.mode = "quarantined"
    bench.probes_failed = 0
    bench.selftest_passed_at = 500
    assert not any(a.kind == "recover" for a in plan(p, 1000, Policy()).actions)
    bench.selftest_passed_at = 990
    new, _ = transition(p, 1000, Policy())
    assert new.benches[0].mode == "standby"


@pytest.mark.parametrize("flag", ["paused", "production", "stale", "future"])
def test_inhibit(flag: str) -> None:
    p = pool()
    p.paused = flag == "paused"
    p.isolated = flag != "production"
    now = {"future": 999, "stale": 1031}.get(flag, 1000)
    assert not plan(p, now, Policy()).actions


def test_backoff_limits_and_compatibility() -> None:
    p = pool()
    for attempts, since, safe in [(2, 800, True), (1, 990, True), (0, 800, False)]:
        p.jobs[0].attempts = attempts
        p.jobs[0].since = since
        p.jobs[0].retry_safe = safe
        assert not any(a.kind == "retry" for a in plan(p, 1000, Policy()).actions)
    p = pool()
    p.benches[2].profile = "orin"
    assert not any(a.kind == "retry" for a in plan(p, 1000, Policy()).actions)
    assert len(plan(pool(), 1000, Policy(max_actions=1)).actions) == 1


def test_sqlite_idempotence(tmp_path: Path) -> None:
    dbfile = tmp_path / "farm.db"
    init(dbfile, ROOT / "pool.json")
    with closing(sqlite3.connect(dbfile)) as db:
        assert local(db, "lab", 1000, Policy(), False).actions
        assert db.execute("SELECT count(*) FROM audit").fetchone() == (0,)
        assert local(db, "lab", 1000, Policy(), True).actions
        assert not local(db, "lab", 1000, Policy(), True).actions
        assert db.execute("SELECT count(*) FROM audit").fetchone() == (1,)
        with pytest.raises(ValueError):
            local(db, "wrong", 1000, Policy(), True)


def test_remote(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORGE_HIL_TOKEN", "test")
    with patch("forge.hil_watch.HTTPSConnection") as client, patch("time.time", return_value=1000):
        conn = client.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.side_effect = [
            pool().model_dump_json(),
            json.dumps({"pool": "lab", "revision": 2}),
        ]
        assert remote("https://example.invalid/lab", "lab", Policy(), True).actions
        assert conn.request.call_args.kwargs["headers"]["If-Match"] == '"1"'
        response.status = 409
        with pytest.raises(RuntimeError):
            remote("https://example.invalid/lab", "lab", Policy(), True)


def test_vendor_stdio(tmp_path: Path) -> None:
    server = tmp_path / "fake.py"
    server.write_text("""from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
server=MCPServer("test")
@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def trace32_get_status()->str:
    return "attached"
server.run()
""")
    probes = [
        Probe(vendor=v, executable=sys.executable, args=[str(server)], tool="trace32_get_status")
        for v in ("trace32", "winidea")
    ]
    result = asyncio.run(capture(Capture(bench="lab", session="one", probes=probes)))
    assert [r["status"] for r in result["events"]] == ["observed", "observed"]
    with pytest.raises(ValueError):
        Probe(vendor="trace32", executable=sys.executable, tool="trace32_run_command")


def test_generated_controls(tmp_path: Path) -> None:
    c = Incident.model_validate_json(CASE.read_bytes())
    assert set(gaps(c)) == {"data", "metric", "capability"}
    path = Path(str(generate(c, tmp_path)["path"]))
    assert generate(c, tmp_path)["path"] == str(path)
    assert check_replay(c, (path / "positive.json").read_bytes()) == 0
    assert check_replay(c, (path / "negative.json").read_bytes()) == 1
    assert check_replay(c, b'{"capabilities":[],"samples":[]}') == 2
    assert (
        subprocess.run(
            [sys.executable, str(path / "prepare.py")],
            input=(path / "positive.json").read_bytes(),
            capture_output=True,
        ).returncode
        == 0
    )
    c.bench_rules = None
    assert "unknown_metric" in gaps(c)
    c.control = []
    assert generate(c, tmp_path)["status"] == "needs_evidence"


def coverage() -> Coverage:
    data = json.loads(CASE.read_bytes())
    return Coverage.model_validate(
        {k: v for k, v in data.items() if k in Coverage.model_fields} | {"match": ["turn-night"]}
    )


def test_sources() -> None:
    text = 'OBS {"scenario":"turn-night","signals":{"age_ms":140}}'
    inputs: list[dict[str, Any]] = [
        {"key": "T-1", "fields": {"description": {"content": [{"text": text}]}}},
        {"number": 8, "body": text},
        {"id": "trace", "logs": [text]},
    ]
    for row in inputs:
        assert normalize(row, [coverage()]).field[0].signals["age_ms"] == 140
        with pytest.raises(ValueError):
            normalize(row, [coverage(), coverage()])


def test_rerun_and_reopen(tmp_path: Path) -> None:
    out = tmp_path / "out"
    result = batch(CASE.parent, [], out, None)
    assert result["replay_failure_rate"] is None
    draft = result["reports"][0]
    path = Path(draft["path"])
    proof = {
        "case_key": draft["case_key"],
        "failing_ref": "bad",
        "fixed_ref": "new",
        "failing": json.loads((path / "negative.json").read_bytes()),
        "fixed": json.loads((path / "positive.json").read_bytes()),
    }
    target = tmp_path / (path.name + ".json")
    target.write_text(json.dumps(proof))
    assert batch(CASE.parent, [], out, tmp_path)["verified"] == 1
    proof["fixed"] = proof["failing"]
    target.write_text(json.dumps(proof))
    assert batch(CASE.parent, [], out, tmp_path)["regressed"] == 1


def test_farm_callback(tmp_path: Path) -> None:
    from forge.farm_triage import Proof
    from forge.field_regression import Replay

    def run(key: str, c: Incident) -> Proof:
        return Proof(
            case_key=key,
            failing_ref="v1",
            fixed_ref="v2",
            failing=Replay(capabilities=c.required_capabilities, samples=c.field),
            fixed=Replay(capabilities=c.required_capabilities, samples=c.control),
        )

    raw = {
        "key": "LAB-2",
        "fields": {
            "summary": "turn-night",
            "description": "expected age_ms=100 ms\nobserved age_ms=127 ms",
        },
    }
    assert normalize(raw, [coverage()]).field[0].signals == {"age_ms": 127}
    summary = batch(CASE.parent, [], tmp_path, None, run)
    assert summary["verified"] == 1
    assert summary["replay_failure_rate"] == 0
    assert summary["reports"][0]["plan"] == []


def test_inbox(tmp_path: Path) -> None:
    reports = [
        {
            "number": 8,
            "labels": [],
            "title": "[Farm field] turn",
            "body": "Sanitized for Forge: yes\n```json\n" + CASE.read_text() + "\n```",
        }
    ]
    subprocess.run(
        [sys.executable, str(ROOT.parents[1] / "tools" / "farm_inbox.py"), str(tmp_path)],
        input=json.dumps(reports),
        text=True,
        check=True,
    )
    assert Incident.model_validate_json((tmp_path / "8.json").read_bytes()).incident == "issue-8"
