"""Provenance: a record with a field of the wrong type is skipped and named, never a crash.

Agent Trace files and git notes come from other tools. Before this, one wrong-typed field
(``"tool": "claude-code"``, ``"contributor": "ai"``, ``"start_line": "2a"``…) raised out
of ``forge score --provenance`` with a traceback and exit 1, which reads like a blocked gate.
"""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from forge import cli, provenance
from tests.test_compliance import _commit, _repo


def _record(**overrides: Any) -> dict[str, Any]:
    """A valid Agent Trace record for c.py line 2, with fields replaced by ``overrides``."""
    rng: dict[str, Any] = {"start_line": 2, "end_line": 2}
    conv: dict[str, Any] = {"contributor": {"type": "ai"}, "ranges": [rng]}
    rec: dict[str, Any] = {"tool": {"name": "claude-code"}, "files": [{"path": "c.py"}]}
    rec["files"][0]["conversations"] = [conv]
    for key, value in overrides.items():
        target = rng if key.endswith("_line") else conv if key in conv else rec
        target[key] = value
    return rec


def _load(tmp_path: Path, records: Any) -> provenance.Sources:
    f = tmp_path / "trace.json"
    f.write_text(json.dumps(records))
    return provenance.load_files([f])


def _spans(sources: provenance.Sources) -> list[provenance.Span]:
    return [s for spans in [*sources.spans.values(), *sources.unscoped.values()] for s in spans]


BAD_FIELDS = {
    "tool_is_a_string": ({"tool": "claude-code"}, "tool isn't an object"),
    "contributor_is_a_string": ({"contributor": "ai"}, "contributor isn't an object"),
    "vcs_is_a_string": ({"vcs": "abc123"}, "vcs isn't an object"),
    "files_is_an_object": ({"files": {"path": "c.py"}}, "files isn't a list of objects"),
    "files_holds_strings": ({"files": ["c.py"]}, "files isn't a list of objects"),
    "ranges_holds_numbers": ({"ranges": [2, 2]}, "ranges isn't a list of objects"),
    "start_line_not_a_number": ({"start_line": "2a"}, "start_line isn't a line number"),
    "start_line_null": ({"start_line": None}, "start_line isn't a line number"),
    "end_line_a_list": ({"end_line": [2]}, "end_line isn't a line number"),
}


@pytest.mark.parametrize("overrides, problem", BAD_FIELDS.values(), ids=BAD_FIELDS.keys())
def test_a_wrong_typed_field_skips_the_record_and_names_it(
    tmp_path: Path, overrides: dict[str, Any], problem: str
) -> None:
    sources = _load(tmp_path, _record(**overrides))
    assert _spans(sources) == []
    assert sources.problems == [f"trace.json: skipped an Agent Trace record ({problem})"]


def test_an_infinite_line_number_is_skipped(tmp_path: Path) -> None:
    f = tmp_path / "trace.json"
    f.write_text(json.dumps(_record()).replace('"start_line": 2', '"start_line": 1e400'))
    sources = provenance.load_files([f])
    assert _spans(sources) == []
    assert sources.problems == [
        "trace.json: skipped an Agent Trace record (start_line isn't a line number)"
    ]


def test_a_good_record_beside_a_bad_one_still_counts(tmp_path: Path) -> None:
    sources = _load(tmp_path, [_record(tool="x"), _record()])
    assert _spans(sources) == [provenance.Span(2, 2, "ai", "claude-code")]
    assert len(sources.problems) == 1


def test_a_bad_record_is_skipped_whole_not_half_attributed(tmp_path: Path) -> None:
    rec = _record()
    rec["files"][0]["conversations"][0]["ranges"].append({"start_line": "x", "end_line": 3})
    sources = _load(tmp_path, rec)
    assert _spans(sources) == []
    assert len(sources.problems) == 1


def test_a_valid_record_is_read_as_before(tmp_path: Path) -> None:
    sources = _load(tmp_path, _record(vcs={"revision": "abc123"}))
    assert sources.spans == {("abc123", "c.py"): [provenance.Span(2, 2, "ai", "claude-code")]}
    assert sources.problems == []


def test_git_ai_metadata_of_the_wrong_shape_keeps_the_spans(tmp_path: Path) -> None:
    for meta in ('{"prompts": ["p1"]}', '{"prompts": {"p1": "cursor"}}',
                 '{"prompts": {"p1": {"agent_id": "cursor"}}}'):  # fmt: skip
        sources = provenance.Sources()
        provenance.add_git_ai(sources, f"c.py\n  p1 1-2\n---\n{meta}", "c" * 40)
        assert sources.spans == {("c" * 40, "c.py"): [provenance.Span(1, 2, "ai", "git-ai")]}


def test_score_with_a_bad_note_shows_the_problem_and_keeps_the_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"c.py": "a = 1\n"}, "base")
    head = _commit(repo, {"c.py": "a = 1\nb = 2\n"}, "head")
    note = json.dumps(_record(tool="claude-code"))
    subprocess.run(["git", "-C", str(repo), "notes", "--ref", "refs/notes/agent-trace",
                    "add", "-m", note, head], check=True, capture_output=True)  # fmt: skip
    args = ["score", "--repo", str(repo), "--base", base, "--head", head, "--only", "scope"]
    plain_code = cli.main(args)
    plain = capsys.readouterr().out
    assert cli.main([*args, "--provenance"]) == plain_code
    out = capsys.readouterr().out
    assert f"note on {head[:12]}: skipped an Agent Trace record (tool isn't an object)" in out
    assert "1 added lines, unknown 100%" in out
    assert plain.split("fingerprint `")[1][:16] in out
