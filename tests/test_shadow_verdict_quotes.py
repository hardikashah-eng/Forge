"""shadow-report reads the verdict Forge recorded, not one quoted in a reply."""

from forge import github
from forge.commands import shadow

OLD = "a" * 40
NEW = "b" * 40


def _scorecard(gate: str, sha: str) -> str:
    tag = f"<!-- forge-verdict gate={gate} sha={sha} -->"
    return f"{github.MARKER}\n{tag}\n> [Disagree with this verdict?](link)\n\n| Dim | Score |"


def test_a_reply_quoting_an_older_scorecard_is_not_a_verdict() -> None:
    reply = "Why was this blocked?\n\n" + "\n".join(
        f"> {line}" for line in _scorecard("block", OLD).splitlines()
    )
    comments = [{"body": _scorecard("pass", NEW)}, {"body": reply}]
    assert shadow.recorded_verdict(comments) == ("pass", NEW)


def test_a_scorecard_pasted_in_a_code_block_is_not_a_verdict() -> None:
    for fence in ("```", "~~~", "```markdown"):
        pasted = f"It said this earlier:\n\n{fence}\n{_scorecard('block', OLD)}\n{fence[:3]}\n"
        comments = [{"body": _scorecard("review", NEW)}, {"body": pasted}]
        assert shadow.recorded_verdict(comments) == ("review", NEW)
    indented = "\n".join(f"    {line}" for line in _scorecard("block", OLD).splitlines())
    assert shadow.recorded_verdict([{"body": _scorecard("pass", NEW)}, {"body": indented}]) == (
        "pass",
        NEW,
    )


def test_a_tag_mentioned_mid_line_is_not_a_verdict() -> None:
    mention = f"Forge wrote `<!-- forge-verdict gate=block sha={OLD} -->` before"
    assert shadow.recorded_verdict([{"body": mention}]) is None


def test_a_tag_after_a_closed_fence_or_other_notes_still_counts() -> None:
    body = f"```\ncode\n```\n<!-- forge-verdict gate=block sha={NEW} -->\r\nrest"
    assert shadow.recorded_verdict([{"body": body}]) == ("block", NEW)
    note = "> ⚠️ agent not registered\n\n" + f"<!-- forge-verdict gate=review sha={NEW} -->\n"
    assert shadow.recorded_verdict([{"body": github.MARKER + "\n" + note}]) == ("review", NEW)


def test_the_newest_of_forges_own_verdicts_wins() -> None:
    comments = [{"body": _scorecard("block", OLD)}, {"body": _scorecard("pass", NEW)}]
    assert shadow.recorded_verdict(comments) == ("pass", NEW)
