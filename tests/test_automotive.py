"""Offline automotive replay contract and negative controls."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from forge.automotive import GROUPS, SKILLS, analyze, grade
from forge.mcp_tools import names

ROOT = Path(__file__).resolve().parents[1]


def sample(name: str = "pair") -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (ROOT / "examples" / "automotive" / f"{name}.json").read_text()
    )
    return data


@pytest.mark.parametrize("name", SKILLS)
def test_skill(name: str) -> None:
    doc = (ROOT / "skills" / name / "SKILL.md").read_text()
    assert f"name: {name}\n" in doc
    fixture = "grader" if name == "agent-evaluation" else "pair"
    p = subprocess.run(
        [sys.executable, "-m", "forge.automotive", name],
        input=json.dumps(sample(fixture)),
        text=True,
        capture_output=True,
        check=True,
    )
    result = json.loads(p.stdout)
    if fixture == "grader":
        assert result["score"] == 100
    else:
        assert result["scenarios"]["turn"]["delta_p99_ms"] == 40
        if name in GROUPS:
            counters = result["scenarios"]["turn"]["counters"]
            assert counters and set(counters) <= set(GROUPS[name])


def test_discovery_and_rca() -> None:
    assert "analyze_drive_replay" in names()
    r = analyze("performance-regression-rca", sample())
    assert r["cause_status"] == "unconfirmed"
    assert r["leads"] == {"turn": ["copy_mb", "cuda_sync_ms"]}
    assert r["plan"]["mode"] == "proposed_only"
    assert r["scenarios"]["turn"]["counters"]["copy_mb"]["largest_change_cycle"] == 3


def test_missing_and_rejected() -> None:
    p = sample()
    p["candidate"]["cycles"].pop()
    p["candidate"]["cycles"][1]["approved"] = False
    r = analyze("release-qualification", p)
    s = r["scenarios"]["turn"]
    assert s["candidate"]["vttr"] == 1 / 3
    assert s["candidate"]["max_bad_burst"] == 2
    assert s["delta_p99_ms"] is None
    assert r["recommendation"] == "hold"


def test_fallback_and_comparability() -> None:
    p = sample()
    p["candidate"]["cycles"][2]["ready"] = 400
    assert analyze("release-qualification", p)["recommendation"] == "review"
    p["policy"]["level"] = "L3"
    assert analyze("release-qualification", p)["unverified"] == ["driver_transition"]
    p["checks"]["driver_transition"] = p["checks"]["hazards"]
    p["candidate"]["bsp"] = "changed"
    r = analyze("release-qualification", p)
    assert r["recommendation"] == "inconclusive"
    assert r["scenarios"]["turn"]["delta_p99_ms"] is None
    p["checks"]["hazards"]["result"] = "fail"
    assert analyze("release-qualification", p)["recommendation"] == "hold"


@pytest.mark.parametrize(
    "patch",
    [
        {"cycle": 2},
        {"cycle": 8},
        {"ready": -1},
        {"ready": None},
        {"metrics": {"copy_mb": float("nan")}},
        {"approved": "yes"},
    ],
)
def test_bad_inputs(patch: dict[str, Any]) -> None:
    p = sample()
    p["candidate"]["cycles"][0].update(patch)
    with pytest.raises(ValueError):
        analyze("release-qualification", p)


def test_grader() -> None:
    p = sample("grader")
    p["observed"]["calls"] = 7
    assert grade(p)["score"] == 90
    p["observed"]["decision"] = "review"
    assert grade(p)["hard_fail"]
    p = sample("grader")
    p["observed"]["evidence"].append("fabricated")
    assert grade(p)["score"] == 0
    p = sample("grader")
    p["unauthorized"] = True
    assert grade(p)["hard_fail"]


def test_copy_window(tmp_path: Path) -> None:
    import sqlite3
    from contextlib import closing

    from forge.drive_copies import copies

    export = tmp_path / "profile #1.sqlite"
    with closing(sqlite3.connect(export)) as db:
        db.execute("CREATE TABLE CUPTI_ACTIVITY_KIND_MEMCPY (start, end, bytes)")
        db.executemany(
            "INSERT INTO CUPTI_ACTIVITY_KIND_MEMCPY VALUES (?,?,?)",
            [(10, 20, 1000000), (12, 25, 2000000), (20, 40, 4000000)],
        )
        db.commit()
    assert copies(export, 10, 20) == {"copy_mb": 3, "copy_ms": 23 / 1e6}
    assert copies(export, 20, 21)["copy_mb"] == 4
    with pytest.raises(ValueError):
        copies(export, 20, 20)
    with pytest.raises(sqlite3.OperationalError):
        copies(tmp_path / "absent", 1, 2)
