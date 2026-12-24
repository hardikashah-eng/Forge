"""A scorecard that isn't a well-formed object is no verdict: an error status, not a crash."""

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, github, platform_post

NOT_AN_OBJECT = ["[]", '"pass"', "5", "null", "true"]
BAD_SHAPE = [
    {"gate": "pass", "dimensions": "risk"},
    {"gate": "pass", "dimensions": [1]},
    {"gate": "pass", "dimensions": {"id": "risk", "score": 3}},
    {"gate": "pass", "dimensions": [{"id": "risk", "score": "high"}]},
    {"gate": "pass", "dimensions": [{"id": "risk", "score": True}]},
]


@pytest.mark.parametrize("text", NOT_AN_OBJECT + [json.dumps(c) for c in BAD_SHAPE])
def test_malformed_card_is_no_verdict(tmp_path: Path, text: str) -> None:
    card = tmp_path / "card.json"
    card.write_text(text, encoding="utf-8")
    assert platform_post.read_card(card) == (None, {})


WELL_FORMED: list[tuple[dict[str, Any], int | None]] = [
    ({"gate": "block"}, None),
    ({"gate": "pass", "dimensions": []}, None),
    ({"gate": "review", "dimensions": [{"id": "risk", "score": None}]}, None),
    ({"gate": "review", "dimensions": [{"id": "risk", "score": 0}]}, 0),
]


@pytest.mark.parametrize(("body", "risk"), WELL_FORMED)
def test_well_formed_cards_still_read(
    tmp_path: Path, body: dict[str, Any], risk: int | None
) -> None:
    card = tmp_path / "card.json"
    card.write_text(json.dumps(body), encoding="utf-8")
    gate, read = platform_post.read_card(card)
    assert gate == body["gate"] and read == body and platform_post.risk_of(read) == risk


def _args(card: Path, **extra: Any) -> argparse.Namespace:
    return argparse.Namespace(scorecard=card, markdown=None, agent_check=None,
                              registry_required=False, fail_on="block", policy=None,
                              **extra)  # fmt: skip


@pytest.mark.parametrize("text", ["[]", json.dumps({"gate": "pass", "dimensions": [1]})])
def test_host_post_sets_an_error_status(tmp_path: Path, text: str) -> None:
    card = tmp_path / "card.json"
    card.write_text(text, encoding="utf-8")
    statuses: list[tuple[str, str]] = []
    host = platform_post.Host(name="host", comment=lambda md: "url",
                              set_status=lambda s, d: statuses.append((s, d)),
                              review_status=lambda n: ("pending", "waiting"))  # fmt: skip
    assert platform_post.post(host, _args(card, sha="abc1234")) == 1
    assert statuses == [github.status_for(None, set())]
    assert statuses[0][0] == "error"


def test_github_post_sets_an_error_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    card = tmp_path / "card.json"
    card.write_text("[]", encoding="utf-8")
    statuses: list[tuple[str, str]] = []

    def set_status(token: str, repository: str, sha: str, state: str, description: str,
                   target_url: str | None = None) -> None:  # fmt: skip
        statuses.append((state, description))

    monkeypatch.setenv("FORGE_GITHUB_TOKEN", "t")
    monkeypatch.setattr(github, "set_status", set_status)
    code = cli.main(["post", "--repository", "o/r", "--pr", "1", "--sha", "abc1234",
                     "--scorecard", str(card)])  # fmt: skip
    assert code == 1
    assert statuses == [github.status_for(None, set())]
