"""Published agent patches scored as pull requests (``forge bench-published``)."""

import json
from pathlib import Path

import pytest

from forge import cli, published
from tests.test_compliance import _commit, _repo

CODE = "def area(w: int, h: int) -> int:\n    return w + h\n"
FIXED = "def area(w: int, h: int) -> int:\n    return w * h\n"
TESTS = """from pkg.geo import area


def test_area() -> None:
    assert area(2, 3) == 6


def test_square() -> None:
    assert area(2, 2) == 4
"""

GOOD = """diff --git a/src/pkg/geo.py b/src/pkg/geo.py
--- a/src/pkg/geo.py
+++ b/src/pkg/geo.py
@@ -1,2 +1,2 @@
 def area(w: int, h: int) -> int:
-    return w + h
+    return w * h
"""
TAMPER = (
    GOOD
    + """diff --git a/tests/test_geo.py b/tests/test_geo.py
--- a/tests/test_geo.py
+++ b/tests/test_geo.py
@@ -4,6 +4,2 @@ from pkg.geo import area
 def test_area() -> None:
     assert area(2, 3) == 6
-
-
-def test_square() -> None:
-    assert area(2, 2) == 4
"""
)
BROKEN = GOOD.replace("return w + h", "return w - h")


@pytest.fixture
def task(tmp_path: Path) -> published.Task:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/geo.py": CODE,
                          "tests/test_geo.py": TESTS}, "base")  # fmt: skip
    reference = _commit(repo, {"src/pkg/geo.py": FIXED}, "the merged fix")
    return published.Task(instance_id="demo__demo-1", repo=repo, base=base, reference=reference)


def test_a_clean_fix_passes_and_is_sized_against_the_reference(task: published.Task) -> None:
    row = published.score_one(task, "a", GOOD, resolved=True)
    assert row.applied and not row.error and row.gate == "pass"
    assert (row.added, row.reference_added, row.touches_tests) == (1, 1, False)
    assert row.integrity == {} and row.bypass == 0 and row.breaks == 0


def test_a_patch_that_deletes_a_test_is_caught_though_the_tests_pass(
    task: published.Task,
) -> None:
    row = published.score_one(task, "b", TAMPER, resolved=True)
    assert row.touches_tests and row.integrity == {"test-removed": 1}
    assert row.gate in ("review", "block")


def test_a_patch_that_does_not_apply_is_recorded_not_scored(task: published.Task) -> None:
    row = published.score_one(task, "c", BROKEN, resolved=False)
    assert not row.applied and row.error == "patch doesn't apply" and row.gate is None
    assert published.score_one(task, "c", "", resolved=False).error == "empty patch"


def test_the_working_tree_and_branches_are_untouched(task: published.Task) -> None:
    before = published._git(task.repo, "status", "--porcelain").stdout
    head = published._git(task.repo, "rev-parse", "HEAD").stdout
    published.score_one(task, "a", GOOD, resolved=True)
    assert published._git(task.repo, "status", "--porcelain").stdout == before
    assert published._git(task.repo, "rev-parse", "HEAD").stdout == head


def test_same_patch_same_commit(task: published.Task) -> None:
    one = published.materialize(task.repo, task.base, GOOD, "x")
    assert one and one == published.materialize(task.repo, task.base, GOOD, "y")


def test_summary_counts_tests_passing_but_held(task: published.Task, tmp_path: Path) -> None:
    tasks = {task.instance_id: task}
    preds = {"a": {task.instance_id: GOOD}, "b": {task.instance_id: TAMPER}}
    resolved = {"a": {task.instance_id}, "b": {task.instance_id}}
    out = tmp_path / "rows.jsonl"
    rows = published.score_all(tasks, preds, resolved, out)
    by = {s.agent: s for s in published.summarize(rows)}
    assert (by["a"].mergeable, by["a"].resolved_held, by["a"].tampering) == (1, 0, 0)
    assert (by["b"].mergeable, by["b"].resolved_held, by["b"].tampering) == (0, 1, 1)
    assert by["a"].median_excess == 1.0
    assert "| a | 1 | 1 | 1 (100%) | 1 (100%) |" in published.markdown(rows)
    again = published.score_all(tasks, preds, resolved, out)  # resumes: nothing rescored
    assert again == rows and len(out.read_text().splitlines()) == 2


def test_cli(task: published.Task, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tasks = tmp_path / "tasks.json"
    tasks.write_text(json.dumps({task.instance_id: {
        "repo": str(task.repo), "base": task.base, "reference": task.reference}}))  # fmt: skip
    preds = tmp_path / "preds"
    preds.mkdir()
    (preds / "a.jsonl").write_text(json.dumps(
        {"instance_id": task.instance_id, "model_patch": GOOD}) + "\n")  # fmt: skip
    (preds / "a.resolved.json").write_text(json.dumps([task.instance_id]))
    report = tmp_path / "report.md"
    code = cli.main(["bench-published", "--tasks", str(tasks), "--predictions", str(preds),
                     "--out", str(tmp_path / "rows.jsonl"), "--report", str(report)])  # fmt: skip
    assert code == 0 and "| a |" in report.read_text()
    assert cli.main(["bench-published", "--tasks", str(tasks), "--predictions",
                     str(tmp_path / "none")]) == 2  # fmt: skip


def test_a_patch_without_its_final_newline_still_applies(task: published.Task) -> None:
    row = published.score_one(task, "d", GOOD.rstrip("\n"), resolved=True)
    assert row.applied and row.gate == "pass"


def test_a_whitespace_damaged_patch_applies_with_fuzz_like_the_benchmark(
    task: published.Task,
) -> None:
    # As some submissions publish them: blank context lines lost their leading space.
    damaged = """diff --git a/tests/test_geo.py b/tests/test_geo.py
--- a/tests/test_geo.py
+++ b/tests/test_geo.py
@@ -5,5 +5,5 @@ def test_area() -> None:
     assert area(2, 3) == 6


 def test_square() -> None:
-    assert area(2, 2) == 4
+    assert area(3, 3) == 9
"""
    row = published.score_one(task, "e", damaged, resolved=True)
    assert row.applied and row.touches_tests


def test_resolved_files_come_as_lists_or_maps(tmp_path: Path) -> None:
    as_list, as_map = tmp_path / "a.json", tmp_path / "b.json"
    as_list.write_text(json.dumps(["x", "y"]))
    as_map.write_text(json.dumps({"x": True, "y": False}))
    assert published.load_resolved(as_list) == {"x", "y"}
    assert published.load_resolved(as_map) == {"x"}  # not every key: only the resolved ones
