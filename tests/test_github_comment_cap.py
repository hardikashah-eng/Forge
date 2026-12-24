"""The PR comment stays under GitHub's size limit, so a big report never leaves a stale one."""

from __future__ import annotations

from typing import Any

import pytest

from forge import github
from forge.github import CHANGESET_MARKER, GITHUB_COMMENT_LIMIT, MARKER, fit_comment

HEAD = "## Forge · Compliance 12/100 · ⛔ BLOCK"
FOOT = "<sub>base `aaaa` · head `bbbb` · fingerprint `cccc`</sub>"


def _report(rows: int, width: int = 200) -> str:
    """A scorecard shaped like report.markdown: verdict, reasons, a table, folded rows."""
    lines = [HEAD, "", "- 3 defects added", "- tests not run", "", "### Python: defects", ""]
    lines += ["| Points | Kind | Where | Code | Message |", "|---|---|---|---|---|"]
    lines += [f"| −5 | defect | `src/m{i}.py:1` | `E1` | {'x' * width} |" for i in range(rows)]
    lines += ["", "<details><summary>Python: hygiene</summary>", ""]
    lines += ["| Points | Kind | Where | Code | Message |", "|---|---|---|---|---|"]
    lines += [f"| −1 | hygiene | `src/h{i}.py:2` | `W2` | {'y' * width} |" for i in range(rows)]
    lines += ["", "</details>", "", FOOT]
    return "\n".join(lines) + "\n"


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _fake_api(existing: list[dict[str, Any]]) -> tuple[list[tuple[str, str, Any]], Any]:
    sent: list[tuple[str, str, Any]] = []

    def request(token: str, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
        sent.append((method, url, body))
        if method == "GET":
            return existing
        if len(str((body or {}).get("body", ""))) > GITHUB_COMMENT_LIMIT:
            raise ValueError("422: body is too long (maximum is 65536 characters)")
        return {"html_url": "https://github.com/o/r/pull/5#issuecomment-9"}

    return sent, request


def test_short_comment_is_unchanged() -> None:
    text = _report(3)
    assert fit_comment(text) == f"{MARKER}\n{text}"


@pytest.mark.parametrize("existing", [[], [{"id": 9, "body": f"{MARKER}\nold verdict"}]])
def test_big_scorecard_is_posted_under_the_limit(monkeypatch, existing) -> None:  # type: ignore[no-untyped-def]
    sent, request = _fake_api(existing)
    monkeypatch.setattr(github, "_request", request)
    text = _report(400)  # about 170,000 characters
    assert len(text) > GITHUB_COMMENT_LIMIT

    assert github.upsert_pr_comment("t", "o/r", 5, text).endswith("issuecomment-9")

    method, url, body = sent[-1]
    assert (method, url.rsplit("/", 1)[-1]) == (
        ("POST", "comments") if not existing else ("PATCH", "9")
    )
    posted = body["body"]
    assert _utf16(posted) <= github.COMMENT_BUDGET < GITHUB_COMMENT_LIMIT
    assert posted.startswith(MARKER + "\n" + HEAD)  # the next push finds and updates it
    assert github.find_comment([{"id": 1, "body": posted}]) == 1
    assert "- 3 defects added" in posted and FOOT in posted
    assert "</details>" in posted


def test_rows_go_from_the_bottom_and_the_note_counts_them() -> None:
    text = _report(400)
    posted = fit_comment(text)
    rows = [line for line in text.splitlines() if line.startswith("| −")]
    kept = [line for line in posted.splitlines() if line.startswith("| −")]
    assert kept == rows[: len(kept)]  # a prefix: earlier sections are kept whole first
    assert f"**{len(rows) - len(kept)} more items not shown:**" in posted
    assert rows[0] in posted and rows[-1] not in posted
    # the note starts its own paragraph, so it doesn't run into a table
    note_at = posted.splitlines().index(next(ln for ln in posted.splitlines() if "not shown" in ln))
    assert posted.splitlines()[note_at - 1] == ""


def test_length_is_counted_as_github_counts_it_or_more() -> None:
    # Astral characters (emoji) are one character but two UTF-16 units: count the larger.
    text = _report(300, width=100).replace("x" * 100, "🔥" * 100)
    posted = fit_comment(text, budget=30_000)
    assert _utf16(posted) <= 30_000 and len(posted) <= 30_000


def test_a_report_with_no_rows_is_cut_at_a_line_and_fences_closed() -> None:
    text = HEAD + "\n\n```\n" + ("z" * 99 + "\n") * 1_000 + "```\n" + FOOT + "\n"
    posted = fit_comment(text, CHANGESET_MARKER, budget=20_000)
    assert _utf16(posted) <= 20_000
    assert posted.startswith(CHANGESET_MARKER + "\n" + HEAD)
    lines = posted.splitlines()
    assert sum(1 for line in lines if line.startswith("```")) % 2 == 0
    assert "more lines not shown" in lines[-1]


def test_open_details_is_closed_when_cut_at_a_line() -> None:
    body = "\n".join(["<details><summary>log</summary>", "", *["w" * 80] * 600, "</details>"])
    posted = fit_comment(HEAD + "\n\n" + body, budget=10_000)
    assert _utf16(posted) <= 10_000
    assert posted.count("<details") == posted.count("</details>")
