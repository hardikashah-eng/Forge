"""backtest.jsonl left half written by a killed replay: skipped and reported, never a crash."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from forge import backtest, cli, proof, replay, rowfile
from forge.backtest import Row
from tests.test_outcomes import history  # noqa: F401 - a fixture

__all__ = ["history"]


def _row(i: int, title: str = "") -> Row:
    return Row(sha=f"{i:012d}", pr=f"#{i}", title=title, lines_changed=i + 1, files_changed=1,
               churn=0, gate="pass", fingerprint="", risk_by_dimension={"risk": i},
               positive=i % 3 == 0, positive_any=i % 3 == 0, repo="a/one")  # fmt: skip


def _line(row: Row) -> bytes:
    return row.model_dump_json().encode("utf-8") + b"\n"


def _cut(path: Path, rows: list[Row], partial: bytes) -> Path:
    """A file as a killed replay leaves it: whole rows, then part of the next one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(_line(r) for r in rows) + partial)
    return path


def test_proof_load_skips_a_partly_written_last_line_and_reports_it(tmp_path: Path) -> None:
    rows = [_row(i) for i in range(4)]
    path = _cut(tmp_path / "s0" / "backtest.jsonl", rows[:3], _line(rows[3])[:40])
    notes: list[str] = []
    assert proof.load([path], warn=notes.append) == rows[:3]
    assert len(notes) == 1 and "partly written last line" in notes[0] and str(path) in notes[0]


def test_proof_load_reports_on_stderr_by_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _cut(tmp_path / "backtest.jsonl", [_row(1)], b'{"sha": "0000')
    assert [r.sha for r in proof.load([path])] == [_row(1).sha]
    assert "partly written last line" in capsys.readouterr().err


def test_a_cut_inside_a_multibyte_character_is_skipped_too(tmp_path: Path) -> None:
    whole = _line(_row(2, title="caf\u00e9 \u2192 done"))
    cut = whole[: whole.index("\u2192".encode()) + 1]  # half of a UTF-8 sequence
    path = _cut(tmp_path / "backtest.jsonl", [_row(1)], cut)
    found = rowfile.read(path)
    assert found.partial_tail and [r.sha for r in found.rows] == [_row(1).sha]


def test_a_complete_last_row_without_its_newline_is_kept(tmp_path: Path) -> None:
    rows = [_row(1), _row(2)]
    path = _cut(tmp_path / "backtest.jsonl", rows[:1], _line(rows[1]).rstrip(b"\n"))
    found = rowfile.read(path)
    assert found.rows == rows and not found.partial_tail


def test_damage_anywhere_but_the_unterminated_last_line_still_raises(tmp_path: Path) -> None:
    middle = _cut(tmp_path / "m.jsonl", [], _line(_row(1))[:30] + b"\n" + _line(_row(2)))
    with pytest.raises(ValidationError):
        proof.load([middle], warn=lambda _: None)
    ended = _cut(tmp_path / "e.jsonl", [_row(1)], _line(_row(2))[:30] + b"\n")
    with pytest.raises(ValidationError):
        rowfile.read(ended)


def test_lines_end_only_at_newline(tmp_path: Path) -> None:
    """str.splitlines would cut this row at the U+2028 in its title."""
    rows = [_row(1, title="first\u2028second"), _row(2, title="form\x0cfeed")]
    path = _cut(tmp_path / "backtest.jsonl", rows, b"")
    assert proof.load([path]) == rows
    assert replay._load(path) == {r.sha: r for r in rows}


def test_coverage_counts_the_cut_pr_as_not_scored(tmp_path: Path) -> None:
    rows = [_row(i) for i in range(3)]
    _cut(tmp_path / "s0" / "backtest.jsonl", rows[:2], _line(rows[2])[:25])
    (tmp_path / "s0" / "plan.json").write_text('{"repo": "a/one", "picks": [{}, {}, {}]}')
    assert "| a/one | 3 | 2 | no |" in proof.coverage(tmp_path)


def test_proof_report_cli_pools_a_timed_out_shard(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [_row(i) for i in range(40)]
    done = _cut(tmp_path / "s0" / "backtest.jsonl", rows[:20], b"")
    cut = _cut(tmp_path / "s1" / "backtest.jsonl", rows[20:39], _line(rows[39])[:50])
    assert cli.main(["proof-report", str(done), str(cut), "--out", str(tmp_path / "p")]) == 0
    err = capsys.readouterr().err
    assert "partly written last line" in err and "39 PRs" in err


def test_mend_cuts_a_partial_line_and_ends_a_complete_one(tmp_path: Path) -> None:
    path = _cut(tmp_path / "a.jsonl", [_row(1)], _line(_row(2))[:33])
    assert rowfile.mend(path) is True
    assert path.read_bytes() == _line(_row(1))
    whole = _cut(tmp_path / "b.jsonl", [_row(1)], _line(_row(2)).rstrip(b"\n"))
    assert rowfile.mend(whole) is False
    assert whole.read_bytes() == _line(_row(1)) + _line(_row(2))
    assert rowfile.mend(whole) is False and rowfile.mend(tmp_path / "missing.jsonl") is False
    assert whole.read_bytes() == _line(_row(1)) + _line(_row(2))


def test_an_interrupted_replay_resumes_and_scores_the_cut_pr_again(
    history: tuple[Path, dict[str, str]],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, _ = history
    out = tmp_path / "bt"
    plan = replay.plan(repo, "demo", count=3, window_days=1)
    first = replay.run(repo, plan, out, runs=1, only=["complexity"])
    path = out / "backtest.jsonl"
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b"".join(lines[:-1]) + lines[-1][:30])  # killed mid-write
    scored: list[str] = []
    real = backtest.score_one

    def counting(*args: object, **kwargs: object) -> Row:
        row = real(*args, **kwargs)  # type: ignore[arg-type]
        scored.append(row.sha)
        return row

    monkeypatch.setattr(backtest, "score_one", counting)
    notes: list[str] = []
    again = replay.run(repo, plan, out, runs=1, only=["complexity"], progress=notes.append)
    assert again == first and len(scored) == 1
    assert "partly written last line" in notes[0]
    found = rowfile.read(path)
    assert not found.partial_tail and sorted(r.sha for r in found.rows) == sorted(
        r.sha for r in first
    )
