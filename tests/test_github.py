from forge.github import CHANGESET_MARKER, MARKER, find_comment, with_marker


def test_finds_existing_scorecard_comment() -> None:
    comments = [
        {"id": 1, "body": "looks good"},
        {"id": 7, "body": with_marker("## Forge · Compliance 90/100")},
    ]
    assert find_comment(comments) == 7


def test_no_scorecard_comment_yet() -> None:
    assert find_comment([{"id": 1, "body": "hi"}]) is None
    assert with_marker("x").startswith(MARKER)


def test_change_set_comment_is_kept_separate() -> None:
    comments = [
        {"id": 3, "body": with_marker("scorecard")},
        {"id": 4, "body": with_marker("change set", CHANGESET_MARKER)},
    ]
    assert find_comment(comments, CHANGESET_MARKER) == 4
    assert find_comment(comments) == 3


def test_gate_status_fails_closed() -> None:
    from forge.github import status_for

    assert status_for("pass", {"block"}) == ("success", "Forge: PASS")
    assert status_for("review", {"block"})[0] == "success"
    assert status_for("review", {"review", "block"})[0] == "failure"
    assert status_for("block", {"block"}) == ("failure", "Forge: BLOCK")
    assert status_for(None, {"block"})[0] == "error"  # no verdict is never a pass


def test_post_sets_status_and_comment(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import json

    from forge import cli, github

    calls: list[tuple[str, ...]] = []
    monkeypatch.setenv("FORGE_GITHUB_TOKEN", "t")

    def fake_comment(token: str, repo: str, pr: int, text: str) -> str:
        calls.append(("comment", str(pr)))
        return "url"

    def fake_status(token: str, repo: str, sha: str, state: str, desc: str, url: str) -> None:
        calls.append(("status", sha, state))

    monkeypatch.setattr(github, "upsert_pr_comment", fake_comment)
    monkeypatch.setattr(github, "set_status", fake_status)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": "block"}))
    md = tmp_path / "card.md"
    md.write_text("## Forge scorecard")
    args = ["post", "--repository", "o/r", "--pr", "5", "--sha", "abc", "--scorecard", str(card),
            "--markdown", str(md)]  # fmt: skip
    assert cli.main(args) == 1
    assert calls == [("comment", "5"), ("status", "abc", "failure")]

    calls.clear()
    assert cli.main(["post", "--repository", "o/r", "--pr", "5", "--sha", "abc"]) == 1
    assert calls == [("status", "abc", "error")]  # no scorecard: error, no comment
