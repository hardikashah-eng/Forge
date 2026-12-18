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
