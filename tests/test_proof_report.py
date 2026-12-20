"""The proof report: pooled replay results, per-dimension verdicts against size, coverage."""

import json
import random
from pathlib import Path

import yaml

from forge import cli, proof
from forge.backtest import Row


def _rows(repo: str, n: int = 400, seed: int = 3) -> list[Row]:
    rng = random.Random(seed)  # noqa: S311 - test data
    rows = []
    for i in range(n):
        bad = rng.random() < 0.15
        hot = rng.randint(55, 100) if bad else rng.randint(0, 70)
        rows.append(Row(
            sha=f"{seed}{i:011d}"[:12], pr=f"#{i}", title="", lines_changed=rng.randint(1, 500),
            files_changed=1, churn=0, gate="review" if hot > 75 else "pass", fingerprint="",
            risk_by_dimension={"risk": hot, "noise": rng.randint(0, 100)}, merged_at=i,
            positive=bad, positive_any=bad, repo=repo, weight=1.0 if bad else 2.0,
        ))  # fmt: skip
    return rows


def _write(path: Path, rows: list[Row]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(r.model_dump_json() + "\n" for r in rows))
    return path


def test_dimensions_that_beat_size_gate_and_the_rest_are_informational(tmp_path: Path) -> None:
    rows = _rows("a/one") + _rows("b/two", seed=4)
    result = proof.build(rows)
    verdicts = {d.id: d.verdict for d in result.dimensions}
    assert verdicts == {"risk": "gating", "noise": "informational"}
    assert [r.repo for r in result.repos] == ["a/one", "b/two"]
    assert result.population > result.rows  # weights stand for the full history
    path = proof.write(result, tmp_path / "out")
    text = path.read_text()
    assert "| noise |" in text and "informational" in text and "Per repository" in text
    assert (
        json.loads((tmp_path / "out" / "dimension-verdicts.json").read_text())["risk"] == "gating"
    )


def test_shards_and_reruns_never_double_count(tmp_path: Path) -> None:
    rows = _rows("a/one", n=50)
    a = _write(tmp_path / "s0" / "backtest.jsonl", rows[:30])
    b = _write(tmp_path / "s1" / "backtest.jsonl", rows[20:])
    assert len(proof.load([a, b])) == 50


def test_coverage_shows_incomplete_shards(tmp_path: Path, capsys: object) -> None:
    rows = _rows("a/one", n=10)
    for shard, part in (("s0", rows[:5]), ("s1", rows[5:7])):
        _write(tmp_path / shard / "backtest.jsonl", part)
        (tmp_path / shard / "plan.json").write_text(json.dumps({"repo": "a/one",
                                                                "picks": [{}] * 10}))  # fmt: skip
    text = proof.coverage(tmp_path)
    assert "| a/one | 10 | 7 | no |" in text


def test_cli(tmp_path: Path) -> None:
    rows = _write(tmp_path / "r" / "backtest.jsonl", _rows("a/one"))
    assert cli.main(["proof-report", str(rows), "--out", str(tmp_path / "p")]) == 0
    assert (tmp_path / "p" / "proof.md").is_file()
    empty = _write(tmp_path / "e" / "backtest.jsonl", [])
    assert cli.main(["proof-report", str(empty), "--out", str(tmp_path / "q")]) == 2
    assert cli.main(["proof-coverage", str(tmp_path)]) == 0


def test_the_workflow_is_manual_read_only_and_runs_no_target_code() -> None:
    flow = yaml.safe_load(Path(".github/workflows/proof.yml").read_text())
    triggers = flow.get("on") or flow.get(True)
    assert set(triggers) == {"workflow_dispatch"}
    assert flow["permissions"] == {"contents": "read"}
    assert "compliance" not in flow["env"]["DIMENSIONS"]
    assert "${{ secrets." not in Path(".github/workflows/proof.yml").read_text()


def test_a_handful_of_positives_proves_nothing() -> None:
    result = proof.build(_rows("a/one", n=60))
    assert {d.verdict for d in result.dimensions} == {"informational"}
    assert all("not proven" in d.reason for d in result.dimensions)
