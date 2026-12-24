"""`forge agent show`: the track record's gate counts add up to the merged PRs it lists."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, registry
from forge.registry import Identity


def _registry(tmp_path: Path, lines: list[Any]) -> Path:
    root = tmp_path / "registry"
    registry.init(root, "org")
    identity = Identity(version="1", owner="team", logins=["bot-login"])
    registry.register(root, "bot", identity, "tester")
    track = root / "track" / "bot.jsonl"
    track.parent.mkdir(parents=True, exist_ok=True)
    track.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return root


def _track_summary(root: Path, capsys: pytest.CaptureFixture[str]) -> str:
    assert cli.main(["agent", "show", "bot", "--registry", str(root)]) == 0
    out = capsys.readouterr().out
    return next(line for line in out.splitlines() if line.startswith("Track record:"))


def test_lines_with_no_gate_are_counted(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # A line recorded from a file that wasn't a scorecard has "gate": null or no gate at all.
    lines = [{"pr": 1, "gate": "pass"}, {"pr": 2, "gate": None}, {"pr": 3},
             {"pr": 4, "gate": "block"}]  # fmt: skip
    summary = _track_summary(_registry(tmp_path, lines), capsys)
    assert summary == (
        "Track record: 4 merged PR(s): 1 pass, 0 review, 1 block, 2 with no gate recorded"
    )


def test_a_line_that_is_not_an_object_is_counted_not_a_crash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = _track_summary(_registry(tmp_path, [{"pr": 1, "gate": "review"}, []]), capsys)
    assert summary == (
        "Track record: 2 merged PR(s): 0 pass, 1 review, 0 block, 1 with no gate recorded"
    )


def test_a_track_with_every_gate_recorded_reads_as_before(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [{"pr": 1, "gate": "pass"}, {"pr": 2, "gate": "review"}, {"pr": 3, "gate": "pass"}]
    summary = _track_summary(_registry(tmp_path, lines), capsys)
    assert summary == "Track record: 3 merged PR(s): 2 pass, 1 review, 0 block"
