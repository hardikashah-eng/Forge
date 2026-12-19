"""Provenance: who wrote the lines a PR adds, from Agent Trace and Git AI records."""

import json
import subprocess
from pathlib import Path

import pytest

from forge import cli, provenance
from tests.test_compliance import _commit, _repo

BASE = "".join(f"x{i} = {i}\n" for i in range(1, 11))


def _note(repo: Path, ref: str, commit: str, text: str) -> None:
    subprocess.run(["git", "-C", str(repo), "notes", "--ref", ref, "add", "-m", text, commit],
                   check=True, capture_output=True)  # fmt: skip


def _trace(path: str, ranges: list[dict[str, object]]) -> str:
    return json.dumps({
        "version": "0.1", "id": "00000000-0000-0000-0000-000000000001",
        "timestamp": "2026-12-18T00:00:00Z", "tool": {"name": "claude-code"},
        "files": [{"path": path, "conversations": [{
            "contributor": {"type": "ai", "model_id": "anthropic/claude-opus-5-5"},
            "ranges": ranges}]}],
    })  # fmt: skip


def _history(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.py": BASE}, "base")
    added = "".join(f"y{i} = {i}\n" for i in range(11, 16))
    c1 = _commit(repo, {"a.py": BASE + added}, "agent adds lines 11-15")
    _note(repo, "refs/notes/agent-trace", c1, _trace("a.py", [
        {"start_line": 11, "end_line": 13},
        {"start_line": 14, "end_line": 15, "contributor": {"type": "human"}},
    ]))  # fmt: skip
    c2 = _commit(repo, {"b.py": "b1 = 1\nb2 = 2\nb3 = 3\nb4 = 4\n"}, "cursor adds b.py")
    log = 'b.py\n  abcdef0123456789 1-2\n---\n{"schema_version": "authorship/3.0.0", '
    log += '"prompts": {"abcdef0123456789": {"agent_id": {"tool": "cursor", "model": "gpt-x"}}}}'
    _note(repo, "refs/notes/ai", c2, log)
    head = _commit(repo, {"a.py": "top = 0\n" + BASE + added}, "a person adds a line on top")
    return repo, base, head


def test_lines_are_traced_through_later_edits(tmp_path: Path) -> None:
    repo, base, head = _history(tmp_path)
    sources = provenance.load_notes(repo, provenance.commits(repo, base, head))
    s = provenance.attribute(repo, base, head, sources)
    assert s.lines == 10
    assert dict(s.files["a.py"]) == {"unknown": 1, "ai": 3, "human": 2}
    assert dict(s.files["b.py"]) == {"ai": 2, "unknown": 2}
    assert s.by_agent == {"claude-code / anthropic/claude-opus-5-5": 3, "cursor / gpt-x": 2}
    assert s.attributed == 7
    text = provenance.markdown(s)
    assert "Provenance (not scored)" in text and "ai 50%" in text


def test_record_files_without_a_revision_describe_the_head(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"c.py": "a = 1\n"}, "base")
    head = _commit(repo, {"c.py": "a = 1\nb = 2\nc = 3\n"}, "head")
    traces = tmp_path / "traces"
    traces.mkdir()
    (traces / "t.json").write_text(_trace("./c.py", [{"start_line": 2, "end_line": 2}]))
    (traces / "broken.json").write_text("{")
    sources = provenance.load_files([traces])
    s = provenance.attribute(repo, base, head, sources)
    assert dict(s.files["c.py"]) == {"ai": 1, "unknown": 1}
    assert any("broken.json" in p for p in s.problems)


def test_no_records_means_unknown_not_human(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"d.py": "a = 1\n"}, "base")
    head = _commit(repo, {"d.py": "a = 1\nb = 2\n"}, "head")
    s = provenance.attribute(repo, base, head, provenance.load_notes(repo, [head]))
    assert dict(s.by_kind) == {"unknown": 1}


def test_score_shows_provenance_without_changing_the_score(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _history(tmp_path)
    args = ["score", "--repo", str(repo), "--base", base, "--head", head, "--only", "complexity"]
    cli.main(args)
    plain = capsys.readouterr().out
    cli.main([*args, "--provenance"])
    with_prov = capsys.readouterr().out
    assert "Provenance (not scored)" in with_prov and "Provenance" not in plain
    fingerprint = plain.split("fingerprint `")[1][:16]
    assert fingerprint in with_prov
