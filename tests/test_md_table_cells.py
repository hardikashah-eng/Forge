"""Names, paths and check names with ``|``, line breaks or backticks stay in their table cell.

The tables checked here are the ones Forge posts on PRs outside ``report.py``: the
provenance and mutation sections of the scorecard, the change-set verdict and the
linked-merge comment.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from forge import changeset, linked_merge, mdtable, mutation, provenance
from forge.changeset import Changeset, Member, MemberResult
from forge.scorecard import Scorecard

PIPE = "|"


def _cells(row: str) -> list[str]:
    """One table row split the way GitHub's table parser does: only an unescaped ``|``
    ends a cell, and ``\\|`` reads as ``|`` afterwards (also inside code spans)."""
    assert row.startswith("|") and row.endswith("|"), row
    parts = re.split(r"(?<!\\)\|", row[1:-1])
    return [p.strip().replace("\\|", "|") for p in parts]


def _table(text: str, header: str) -> list[list[str]]:
    """The rows of the table whose header row starts with ``header``, header included."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header))
    rows = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        rows.append(_cells(line))
    del rows[1]  # the |---| delimiter row
    return rows


def _span(text: str) -> str:
    """The text of one GFM code span, checking that nothing inside closes it early."""
    fence = re.match(r"`+", text)
    assert fence is not None, text
    ticks = fence.group(0)
    assert text.endswith(ticks), text
    body = text[len(ticks) : -len(ticks)]
    assert ticks not in re.findall(r"`+", body), text
    if len(body) > 1 and body[0] == " " and body[-1] == " " and body.strip():
        body = body[1:-1]
    return body


# ---------- the helpers ----------


def test_cell_escapes_pipes_and_joins_lines() -> None:
    assert mdtable.cell(f"a{PIPE}b\nc") == "a\\|b c"
    assert mdtable.cell("plain") == "plain"


@pytest.mark.parametrize(
    "text",
    ["src/a.py", f"docs/a{PIPE}b.md", "x`y.py", "`lead.py", "trail.py`", "a``b`c", " sp "],
)
def test_code_keeps_the_text_in_one_span(text: str) -> None:
    out = mdtable.code(text)
    (only,) = _cells(f"| {out} |")
    assert _span(only) == text


def test_code_of_empty_text_is_empty() -> None:
    assert mdtable.code("") == ""


# ---------- the PR comment tables ----------


def test_provenance_file_with_a_pipe_keeps_its_counts_in_their_columns() -> None:
    path = f"docs/a{PIPE}b.md"
    summary = provenance.Summary(lines=3, by_kind=Counter(ai=2, human=1),
                                 files={path: Counter(ai=2, human=1)})  # fmt: skip
    header, row = _table(provenance.markdown(summary), "| File |")

    assert len(row) == len(header) == 5
    assert _span(row[0]) == path
    assert row[1:] == ["2", "0", "1", "0"]


def test_provenance_file_with_a_backtick_stays_one_code_span() -> None:
    path = "notes/x`y.md"
    summary = provenance.Summary(lines=1, by_kind=Counter(ai=1), files={path: Counter(ai=1)})
    _, row = _table(provenance.markdown(summary), "| File |")

    assert _span(row[0]) == path


def _mutant(path: str, original: str = "a + b") -> mutation.Mutant:
    return mutation.Mutant(path=path, line=7, col=0, end_line=7, end_col=5, operator="arithmetic",
                           original=original, replacement="a - b", outcome="survived")  # fmt: skip


def test_mutation_survivor_in_a_file_with_a_pipe_stays_in_its_row() -> None:
    path = f"pkg/a{PIPE}b.py"
    evidence = mutation.MutationEvidence(base="b0", head="h1", policy_revision="p",
                                         status="measured", mutants=[_mutant(path)])  # fmt: skip
    header, row = _table(mutation.markdown(evidence), "| Where |")

    assert len(row) == len(header) == 2
    assert _span(row[0]) == f"{path}:7"
    assert row[1].startswith("`a + b` → `a - b` (arithmetic")


def test_mutation_original_with_a_backtick_and_pipe_stays_in_its_span() -> None:
    original = f'"`" {PIPE} x'
    evidence = mutation.MutationEvidence(base="b0", head="h1", policy_revision="p",
                                         status="measured",
                                         mutants=[_mutant("pkg/m.py", original)])  # fmt: skip
    header, row = _table(mutation.markdown(evidence), "| Where |")

    assert len(row) == len(header) == 2
    assert _span(row[1].split(" → ")[0]) == original


def _decision(name: str, blockers: list[str]) -> linked_merge.Decision:
    member = linked_merge.MemberDecision(
        name=name, label="org/api#1", pr_state="open", head="a" * 40, scored_head="a" * 40,
        ready=False, blockers=blockers, status="pending", description="waiting",
    )  # fmt: skip
    return linked_merge.Decision(
        link="JIRA-7", outcome="waiting", headline="waiting on it", fingerprint="f" * 64,
        verdict_fingerprint="v" * 64, verdict_gate="pass", order=[name], members=[member],
    )  # fmt: skip


def test_linked_merge_names_and_check_names_with_pipes_stay_in_their_cells() -> None:
    name = f"api{PIPE}v2"
    blockers = [f"failing: build {PIPE} linux", "is a draft"]
    header, row = _table(linked_merge.markdown(_decision(name, blockers)), "| # |")

    assert len(row) == len(header) == 7
    assert row[1] == name
    assert row[6] == f"failing: build {PIPE} linux; is a draft"


def test_linked_merge_blocker_with_a_line_break_stays_in_the_row() -> None:
    text = linked_merge.markdown(_decision("api", ["failing: lint\nstep 2"]))
    header, row = _table(text, "| # |")

    assert len(row) == len(header) == 7
    assert row[6] == "failing: lint step 2"
    assert "step 2" not in text.split("| # |", 1)[1].split("\n<sub>", 1)[1]


def _changeset(names: list[str]) -> Changeset:
    card = Scorecard(base="b0", head="h1", policy_revision="p", gate="pass", dimensions=[],
                     fingerprint="c" * 64)  # fmt: skip
    members = [MemberResult(member=Member(name=n, repo=Path("."), base="main"), changed_lines=4,
                            scorecard=card) for n in names]  # fmt: skip
    dims = [changeset.AggregatedDimension(id="risk", title="Risk", direction="lower_is_better",
                                          method="max", score=10, gate="pass",
                                          member_scores=dict.fromkeys(names, 10))]  # fmt: skip
    return Changeset(link="JIRA-7", gate="pass", members=members, dimensions=dims,
                     spec_sha256="s" * 64, fingerprint="f" * 64)  # fmt: skip


def test_changeset_member_named_with_a_pipe_keeps_both_tables_aligned() -> None:
    names = [f"api{PIPE}v2", "web"]
    text = changeset.markdown(_changeset(names))

    header, row = _table(text, "| Dimension |")
    assert len(row) == len(header) == 6
    assert header[3:5] == names
    members = _table(text, "| Member |")
    assert [len(r) for r in members] == [4, 4, 4]
    assert [r[0] for r in members[1:]] == names
