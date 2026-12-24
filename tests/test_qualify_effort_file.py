"""The agent's FORGE_EFFORT_FILE is read without following links or trusting its shape.

The agent writes that file in its own case folder, and Forge reads it as itself after the
run. A symlink or hard link there must not put another file Forge can read into the
report, and whatever the agent writes must not break the report it lands in.
"""

import json
import os
from pathlib import Path

import pytest

from forge import qualify, suite

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "suites" / "example.v1"
NOOP_CASE = "calc-add-already-correct"  # no hidden check runs, so each case is quick
LOOSE = qualify.Thresholds(require_isolation=False)


def _operator_file(tmp_path: Path) -> Path:
    """A JSON file only the operator should see (a stand-in for any readable JSON)."""
    private = tmp_path / "operator" / "settings.json"
    private.parent.mkdir()
    private.write_text(json.dumps({"operator_only": "do-not-report"}), encoding="utf-8")
    return private


def _run(tmp_path: Path, command: str) -> qualify.Report:
    agent = qualify.AgentSpec(name="effort-agent", version="1", command=command)
    return qualify.qualify(agent, suite.load(EXAMPLE), tmp_path / "out", thresholds=LOOSE,
                           only=[NOOP_CASE])  # fmt: skip


def test_a_symlinked_effort_file_is_not_followed(tmp_path: Path) -> None:
    private = _operator_file(tmp_path)
    report = _run(tmp_path, f'ln -s "{private}" "$FORGE_EFFORT_FILE"')
    reported = report.cases[0].effort.reported
    assert "operator_only" not in reported
    assert "link" in reported["error"]
    assert "do-not-report" not in (tmp_path / "out" / "report.json").read_text(encoding="utf-8")


def test_a_hard_linked_effort_file_is_not_read(tmp_path: Path) -> None:
    private = _operator_file(tmp_path)
    report = _run(tmp_path, f'ln "{private}" "$FORGE_EFFORT_FILE"')
    reported = report.cases[0].effort.reported
    assert "operator_only" not in reported
    assert "hard link" in reported["error"]


def test_json_that_is_not_an_object_leaves_a_loadable_report(tmp_path: Path) -> None:
    report = _run(tmp_path, "printf '[1, 2]' > \"$FORGE_EFFORT_FILE\"")
    assert "not an object" in report.cases[0].effort.reported["error"]
    loaded = qualify.load_report(tmp_path / "out" / "report.json")
    assert loaded.cases[0].effort.reported == report.cases[0].effort.reported


def test_a_plain_effort_file_is_still_reported(tmp_path: Path) -> None:
    report = _run(tmp_path, 'printf \'{"tokens": 12, "turns": 3}\' > "$FORGE_EFFORT_FILE"')
    assert report.cases[0].effort.reported == {"tokens": 12, "turns": 3}


# ── the reader on its own ───────────────────────────────────────────────────────────


def test_no_effort_file_reports_nothing(tmp_path: Path) -> None:
    assert qualify._reported_effort(tmp_path / "effort.json") == {}


def test_a_fifo_does_not_stall_the_run(tmp_path: Path) -> None:
    effort = tmp_path / "effort.json"
    os.mkfifo(effort)
    assert qualify._reported_effort(effort) == {}


def test_a_folder_reports_nothing(tmp_path: Path) -> None:
    (tmp_path / "effort.json").mkdir()
    assert qualify._reported_effort(tmp_path / "effort.json") == {}


def test_an_oversized_effort_file_is_not_read(tmp_path: Path) -> None:
    effort = tmp_path / "effort.json"
    padding = "x" * qualify.EFFORT_FILE_MAX_BYTES
    effort.write_text(json.dumps({"padding": padding}), encoding="utf-8")
    assert "over" in qualify._reported_effort(effort)["error"]


@pytest.mark.parametrize("body", [b"not json", b"\xff\xfe{}", b'"a string"', b"null"])
def test_bad_contents_are_noted_not_raised(tmp_path: Path, body: bytes) -> None:
    effort = tmp_path / "effort.json"
    effort.write_bytes(body)
    assert set(qualify._reported_effort(effort)) == {"error"}


def test_the_reader_refuses_a_symlink(tmp_path: Path) -> None:
    effort = tmp_path / "effort.json"
    effort.symlink_to(_operator_file(tmp_path))
    assert set(qualify._reported_effort(effort)) == {"error"}
