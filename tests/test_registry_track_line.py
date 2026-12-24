"""`forge agent record` refuses a file that isn't a scorecard instead of crashing.

The track record is append-only (``forge registry verify`` refuses a removed line), so
``registry.track_line`` checks the card before a line is built: a JSON value that isn't an
object, dimensions that aren't a list of objects with a string id, or a card with no gate
(the effort JSON passed as the card) is a RegistryError, which the CLI prints as
``forge: ...`` with exit code 2 and nothing appended.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forge import registry
from forge.cli import main
from forge.dimensions import DimensionResult
from forge.registry import Identity, RegistryError
from forge.scorecard import Scorecard

MALFORMED: dict[str, tuple[Any, str]] = {
    "array": ([], "is an array, not a JSON object"),
    "string": ("x", "is a string, not a JSON object"),
    "number": (3, "is a number, not a JSON object"),
    "null": (None, "is null, not a JSON object"),
    "dimensions-string": ({"gate": "pass", "dimensions": "risk"}, "dimensions that are a string"),
    "dimensions-null": ({"gate": "pass", "dimensions": None}, "dimensions that are null"),
    "dimensions-object": ({"gate": "pass", "dimensions": {"id": "risk"}}, "dimensions that are an"),
    "dimension-without-id": (
        {"gate": "pass", "dimensions": [{"id": "risk", "score": 1}, {"score": 3}]},
        "position 1 without a string id",
    ),
    "dimension-not-object": ({"gate": "pass", "dimensions": [5]}, "position 0 without a string"),
    "dimension-id-number": ({"gate": "pass", "dimensions": [{"id": 7}]}, "position 0 without"),
    "effort-json-as-card": ({"tokens": 1200, "cost_usd": 0.4}, "has no gate"),
    "unknown-gate": ({"gate": "fail", "dimensions": []}, "has no gate of pass, review or block"),
}


def _write(tmp_path: Path, name: str, value: Any) -> Path:
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def _card() -> dict[str, Any]:
    """A card as `forge score --json` writes it."""
    risk = DimensionResult(id="risk", title="Risk", direction="lower_is_better", score=12)
    card = Scorecard(base="a" * 40, head="b" * 40, policy_revision="c" * 40, gate="review",
                     dimensions=[risk], fingerprint="f" * 64)  # fmt: skip
    value: dict[str, Any] = json.loads(card.model_dump_json())
    return value


@pytest.mark.parametrize("name", sorted(MALFORMED))
def test_track_line_refuses_a_malformed_card(tmp_path: Path, name: str) -> None:
    value, message = MALFORMED[name]
    with pytest.raises(RegistryError, match=message):
        registry.track_line(_write(tmp_path, name, value), None, "o/r", 1)


def test_track_line_names_a_missing_card_or_effort_file(tmp_path: Path) -> None:
    with pytest.raises(RegistryError, match="can't read the scorecard"):
        registry.track_line(tmp_path / "missing.json", None, "o/r", 1)
    card = _write(tmp_path, "card", _card())
    with pytest.raises(RegistryError, match="can't read the effort JSON"):
        registry.track_line(card, tmp_path / "missing-effort.json", "o/r", 1)


def test_track_line_still_reads_a_real_scorecard(tmp_path: Path) -> None:
    card = _write(tmp_path, "card", _card())
    effort = _write(tmp_path, "effort", {"tokens": 1200})
    line = registry.track_line(card, effort, "o/r", 7)
    assert line == {"repository": "o/r", "pr": 7, "head": "b" * 40, "gate": "review",
                    "fingerprint": "f" * 64, "scores": {"risk": 12},
                    "effort": {"tokens": 1200}}  # fmt: skip


def _registry(tmp_path: Path) -> Path:
    root = tmp_path / "reg"
    registry.init(root, "test")
    identity = Identity(version="1", owner="platform", logins=["bot[bot]"])
    registry.register(root, "bot", identity, by="tester")
    return root


def _record(root: Path, card: Path) -> int:
    return main(["agent", "record", "--registry", str(root), "--name", "bot",
                 "--repository", "o/r", "--pr", "3", "--scorecard", str(card)])  # fmt: skip


@pytest.mark.parametrize("name", ["array", "string", "dimensions-string",
                                  "dimension-without-id", "effort-json-as-card"])  # fmt: skip
def test_agent_record_exits_2_and_appends_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    root = _registry(tmp_path)
    assert _record(root, _write(tmp_path, name, MALFORMED[name][0])) == 2
    err = capsys.readouterr().err
    assert err.startswith("forge: scorecard ") and "Traceback" not in err
    assert registry.track(root, "bot") == []


def test_agent_record_appends_a_real_scorecard(tmp_path: Path) -> None:
    root = _registry(tmp_path)
    assert _record(root, _write(tmp_path, "card", _card())) == 0
    [line] = registry.track(root, "bot")
    assert (line["pr"], line["gate"], line["scores"]) == (3, "review", {"risk": 12})
