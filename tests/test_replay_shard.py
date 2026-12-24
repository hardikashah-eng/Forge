"""``forge replay --shard I/N``: shards count from 0, and a shard that can't exist is refused
before anything is cloned, planned or scored (it used to score nothing and exit 0)."""

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, replay
from forge.backtest import Row
from forge.commands import replay as replay_cmd
from tests.test_outcomes import history  # noqa: F401 - a fixture

__all__ = ["history"]

BAD = ["3/3", "2/2", "1/0", "0/0", "0", "0/1/2", "a/b", "/3", "1/", "0/-1", ""]


def _args(repo: Path, out: Path, shard: str) -> list[str]:
    return ["replay", str(repo), "--controls-per-positive", "0", "--count", "3", "--runs",
            "1", "--only", "complexity", "--window-days", "30", "--out", str(out),
            "--shard", shard]  # fmt: skip


@pytest.mark.parametrize(("text", "expected"), [("0/1", (0, 1)), ("0/3", (0, 3)),
                                                ("2/3", (2, 3))])  # fmt: skip
def test_parse_shard_reads_zero_based_shards(text: str, expected: tuple[int, int]) -> None:
    assert replay_cmd.parse_shard(text) == expected


@pytest.mark.parametrize("text", BAD)
def test_parse_shard_refuses_shards_that_cannot_exist(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="shards count from 0"):
        replay_cmd.parse_shard(text)


@pytest.mark.parametrize("text", BAD)
def test_cli_refuses_a_bad_shard_before_planning(
    text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_plan(*_a: Any, **_k: Any) -> None:
        raise AssertionError("planned a replay for a shard that can't exist")

    monkeypatch.setattr(replay, "plan", no_plan)
    with pytest.raises(SystemExit) as exc:
        cli.main(_args(tmp_path, tmp_path / "out", text))
    assert exc.value.code == 2
    assert "--shard" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_cli_passes_the_parsed_shard_to_the_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[int, int]] = []

    def fake_run(*_a: Any, shard: tuple[int, int], **_k: Any) -> list[Row]:
        seen.append(shard)
        return []

    monkeypatch.setattr(replay, "plan", lambda *_a, **_k: None)
    monkeypatch.setattr(replay, "run", fake_run)
    assert cli.main(_args(tmp_path, tmp_path / "out", "1/3")) == 0
    args = _args(tmp_path, tmp_path / "default", "0/1")[:-2]  # --shard left out
    assert cli.main(args) == 0
    assert seen == [(1, 3), (0, 1)]


def test_zero_based_shards_cover_the_whole_plan(
    history: tuple[Path, dict[str, str]],  # noqa: F811
    tmp_path: Path,
) -> None:
    repo, _ = history
    for i in range(2):
        assert cli.main(_args(repo, tmp_path / f"s{i}", f"{i}/2")) == 0
    plan = json.loads((tmp_path / "s0" / "plan.json").read_text(encoding="utf-8"))
    files = [tmp_path / f"s{i}" / "backtest.jsonl" for i in range(2)]
    scored = [line for f in files for line in f.read_text(encoding="utf-8").splitlines()]
    assert len(plan["picks"]) == 3
    assert len(scored) == len(plan["picks"])
