"""Security baseline: head SARIF compared with a scan of the base, shown and never scored."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, sarifbase, scorecard
from tests.test_compliance import _commit, _repo

# Base: an old sink on line 2 and an old finding on line 5.
BASE = "def handler(req):\n    run(req)\n\n\ndef legacy():\n    eval('1')\n"
# Head: a line added at the top shifts everything by one; line 1 is new; `legacy` is edited.
HEAD = "import os\ndef handler(req):\n    run(req)\n\n\ndef legacy():\n    eval('2')\n"


def _sarif(path: Path, tool: str, results: list[dict[str, Any]], *, revision: str | None = None,
           version: str = "1.0") -> Path:  # fmt: skip
    run: dict[str, Any] = {"tool": {"driver": {"name": tool, "version": version}},
                           "results": results}  # fmt: skip
    if revision is not None:
        run["versionControlProvenance"] = [{"repositoryUri": "x", "revisionId": revision}]
    path.write_text(json.dumps({"version": "2.1.0", "runs": [run]}), encoding="utf-8")
    return path


def _res(rule: str, uri: str, line: int, *, level: str = "error", msg: str | None = None,
         prints: dict[str, str] | None = None) -> dict[str, Any]:  # fmt: skip
    res: dict[str, Any] = {"ruleId": rule, "level": level, "message": {"text": msg or rule},
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": uri},
                                            "region": {"startLine": line}}}]}  # fmt: skip
    if prints:
        res["partialFingerprints"] = prints
    return res


@pytest.fixture
def pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"app/views.py": BASE, "app/old.py": "x = 1\ny = 2\n"}, "base")
    head = _commit(repo, {"app/views.py": HEAD}, "head")
    return repo, base, head


def test_disagreements_with_the_line_rule_are_listed(pr: tuple[Path, str, str],
                                                     tmp_path: Path) -> None:  # fmt: skip
    repo, base, head = pr
    base_report = _sarif(tmp_path / "base.sarif", "CodeQL", [
        _res("py/old-sink", "app/views.py", 2),  # line 2 at base, line 3 at head
        _res("py/eval", "app/views.py", 6),  # the eval line, edited by the PR
        _res("py/fixed", "app/old.py", 1),  # gone at the head
    ], revision=base)  # fmt: skip
    head_report = _sarif(tmp_path / "head.sarif", "CodeQL", [
        _res("py/old-sink", "app/views.py", 3),  # same finding, moved by the diff
        _res("py/eval", "app/views.py", 7),  # on an edited line, but already on the base
        _res("py/injection", "app/views.py", 3, msg="flow into run"),  # new, untouched line
        _res("py/import", "app/views.py", 1, level="warning"),  # new, added line
    ], revision=head)  # fmt: skip

    b = sarifbase.compare(repo, base, head, [base_report], [head_report])

    assert [(e.rule, e.line, e.severity) for e in b.new_elsewhere] == [("py/injection", 3, "high")]
    assert [(e.rule, e.on_added_line) for e in b.new_on_added] == [("py/import", True)]
    assert [(e.rule, e.match) for e in b.existing_on_added] == [("py/eval", "message")]
    assert b.existing_elsewhere == 1  # py/old-sink, found by moving its line through the diff
    assert [(e.rule, e.path) for e in b.fixed] == [("py/fixed", "app/old.py")]
    assert b.disagreements == 2
    assert [r.revision for r in b.reports] == ["match", "match"]
    assert b.warnings == []
    md = sarifbase.markdown(b)
    assert "New findings on lines the PR didn't touch" in md
    assert "py/injection" in md and "shown only, not scored" in md


def test_fingerprints_match_first_and_need_every_shared_key(pr: tuple[Path, str, str],
                                                           tmp_path: Path) -> None:  # fmt: skip
    repo, base, head = pr
    base_report = _sarif(tmp_path / "b.sarif", "CodeQL", [
        _res("r", "app/views.py", 2, prints={"lineHash": "aa", "col": "4"}),
        _res("r", "app/views.py", 5, msg="other", prints={"lineHash": "bb", "col": "4"}),
    ])  # fmt: skip
    head_report = _sarif(tmp_path / "h.sarif", "CodeQL", [
        # Reported on a different line than the diff predicts, but the scanner's own
        # fingerprint says it's the same result.
        _res("r", "app/views.py", 6, prints={"lineHash": "aa", "col": "4"}),
        # Shares only the weak column value with the second base result: not a match.
        _res("r", "app/views.py", 3, msg="new", prints={"lineHash": "cc", "col": "4"}),
    ])  # fmt: skip
    b = sarifbase.compare(repo, base, head, [base_report], [head_report])
    # The diff would move base line 2 to head line 3, so only the fingerprint finds line 6.
    assert b.existing_elsewhere == 1 and b.existing_on_added == []
    assert [e.message for e in b.new_elsewhere + b.new_on_added] == ["new"]
    assert [e.message for e in b.fixed] == ["other"]


def test_revisions_and_tools_are_checked(pr: tuple[Path, str, str], tmp_path: Path) -> None:
    repo, base, head = pr
    stale = _sarif(tmp_path / "head.sarif", "Semgrep", [_res("r", "app/views.py", 3)],
                   revision=base)  # fmt: skip
    short = _sarif(tmp_path / "base.sarif", "Semgrep", [], revision=base[:7], version="1.1")
    extra = _sarif(tmp_path / "osv.sarif", "osv-scanner", [_res("GHSA-1", "app/old.py", 1)])
    b = sarifbase.compare(repo, base, head, [short], [stale, extra])
    by_name = {r.name: r.revision for r in b.reports}
    assert by_name == {"base.sarif": "match", "head.sarif": "mismatch", "osv.sarif": "not-stated"}
    text = "\n".join(b.warnings)
    assert f"says it scanned {base[:12]}, not {head[:12]}" in text
    assert "osv.sarif doesn't say which commit it scanned" in text
    assert "base scan didn't run osv-scanner" in text
    assert "Semgrep versions differ (base 1.1, head 1.0)" in text
    # The tool the base never ran isn't called new.
    assert all(e.tool != "osv-scanner" for e in b.new_elsewhere + b.new_on_added)


def test_renamed_file_and_absolute_paths(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    body = "".join(f"line{i} = {i}\n" for i in range(1, 30))
    base = _commit(repo, {"src/a.py": body}, "base")
    (repo / "src/a.py").rename(repo / "src/b.py")
    head = _commit(repo, {"src/b.py": "import x\n" + body}, "head")
    base_report = _sarif(tmp_path / "b.sarif", "T", [_res("r", "file:///w/r/src/a.py", 10)])
    head_report = _sarif(tmp_path / "h.sarif", "T", [_res("r", "/other/root/src/b.py", 11)])
    b = sarifbase.compare(repo, base, head, [base_report], [head_report])
    # Security sees the renamed file as all added (no rename detection), so it counts the
    # finding; the baseline finds it on the base through the rename.
    assert [(e.path, e.match) for e in b.existing_on_added] == [("src/b.py", "location")]
    assert b.fixed == [] and b.new_elsewhere == []


def test_head_line_through_hunks() -> None:
    lines = sarifbase.LineMap.__new__(sarifbase.LineMap)
    lines._renamed, lines.deleted = {}, set()
    # 2 lines inserted after line 3; lines 10-11 replaced by 1 line; line 20 deleted.
    lines._moved = {"f": [(3, 0, 4, 2), (10, 2, 12, 1), (20, 1, 20, 0)]}
    assert [lines.head_line("f", n) for n in (1, 3, 4, 9, 10, 11, 12, 19, 20, 21)] == [
        1, 3, 6, 11, None, None, 13, 20, None, 21,
    ]  # fmt: skip


def test_unreadable_report_is_an_error(pr: tuple[Path, str, str], tmp_path: Path) -> None:
    repo, base, head = pr
    bad = tmp_path / "bad.sarif"
    bad.write_text("{not json", encoding="utf-8")
    ok = _sarif(tmp_path / "ok.sarif", "T", [])
    with pytest.raises(sarifbase.ReportError, match="can't be read"):
        sarifbase.compare(repo, base, head, [ok], [bad])
    with pytest.raises(sarifbase.ReportError, match="missing"):
        sarifbase.compare(repo, base, head, [tmp_path / "nope.sarif"], [ok])


def test_cli_exit_codes(pr: tuple[Path, str, str], tmp_path: Path,
                        capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    repo, base, head = pr
    b = _sarif(tmp_path / "b.sarif", "T", [], revision=base)
    h = _sarif(tmp_path / "h.sarif", "T", [_res("r", "app/views.py", 3)])
    args = ["sarif-baseline", "--repo", str(repo), "--base", base, "--head", head,
            "--base-sarif", str(b), "--head-sarif", str(h)]  # fmt: skip
    assert cli.main(args) == 0
    assert "New, on lines the PR didn't touch" in capsys.readouterr().out
    assert cli.main([*args, "--require-revision"]) == 1  # the head report states no commit
    assert "h.sarif" in capsys.readouterr().err
    assert cli.main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [e["rule"] for e in data["new_elsewhere"]] == ["r"]
    assert cli.main([*args[:-1], str(tmp_path / "missing.sarif")]) == 2


def test_score_shows_the_section_but_never_scores_it(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    repo, base, head = pr
    b = _sarif(tmp_path / "b.sarif", "T", [])
    h = _sarif(tmp_path / "h.sarif", "T", [_res("r", "app/views.py", 3)])
    monkeypatch.setenv("FORGE_SARIF", str(h))
    plain = scorecard.score(repo, base, head, only=["security"])
    common = ["score", "--repo", str(repo), "--base", base, "--head", head, "--only", "security",
              "--sarif", str(h), "--fail-on", "never"]  # fmt: skip
    cli.main(common)
    without = capsys.readouterr().out
    cli.main([*common, "--base-sarif", str(b)])
    with_baseline = capsys.readouterr().out
    assert "Security baseline" not in without
    assert "Security baseline (shown only, not scored)" in with_baseline
    again = scorecard.score(repo, base, head, only=["security"])
    assert again.fingerprint == plain.fingerprint
    assert again.dimension("security") == plain.dimension("security")
