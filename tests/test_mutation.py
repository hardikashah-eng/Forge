"""Mutation testing on changed lines (FRG-05): seeded mutants are caught or reported, a
test that asserts nothing is flagged, and the result is evidence that never gates."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from forge import cli, mutation
from forge.context import open_context
from tests.test_compliance import _commit, _repo

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
LIB_TEST = "from lib import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n"
GRADE = LIB + (
    "\n\ndef grade(score: int) -> str:\n"
    "    if score >= 90:\n"
    '        return "A"\n'
    "    if score >= 50:\n"
    '        return "pass"\n'
    '    return "fail"\n'
)
STRONG = (
    "from lib import grade\n\n\ndef test_grade_edges() -> None:\n"
    '    assert grade(90) == "A"\n    assert grade(89) == "pass"\n'
    '    assert grade(50) == "pass"\n    assert grade(49) == "fail"\n'
)
WEAK = (  # no boundary values: the >= / > mutants survive
    "from lib import grade\n\n\ndef test_grade_middles() -> None:\n"
    '    assert grade(95) == "A"\n    assert grade(70) == "pass"\n'
    '    assert grade(10) == "fail"\n'
)
NO_ASSERT = (  # runs the code and checks nothing
    "from lib import grade\n\n\ndef test_grade_runs() -> None:\n"
    "    grade(95)\n    grade(70)\n    grade(10)\n"
)


def _pr(tmp_path: Path, head_files: dict[str, str | None]) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": LIB_TEST}, "base")
    head = _commit(repo, head_files, "head")
    return repo, base, head


def _mutate(
    repo: Path, base: str, head: str, budget: mutation.Budget | None = None
) -> mutation.MutationEvidence:
    with open_context(repo, base, head) as ctx:
        return mutation.collect(ctx, timeout=300, budget=budget or mutation.Budget(),
                                mutant_timeout=60)  # fmt: skip


# ── making mutants (no tests run) ────────────────────────────────────────────────────


def test_only_changed_lines_are_mutated_in_a_fixed_order() -> None:
    source = GRADE
    lines = {6, 7}  # `if score >= 90:` and `return "A"`
    first = mutation.mutants_for("lib.py", source, lines, per_line=1)
    assert [(m.line, m.operator, m.original, m.replacement) for m in first] == [
        (6, "boundary", "score >= 90", "(score > 90)"),
        (7, "return-none", '"A"', "None"),
    ]
    assert first == mutation.mutants_for("lib.py", source, lines, per_line=1)
    assert mutation.mutants_for("lib.py", source, set(), per_line=1) == []


def test_per_line_keeps_the_highest_priority_operators() -> None:
    source = "def f(x: int, y: bool) -> bool:\n    return x > 1 and not y\n"
    one = mutation.mutants_for("f.py", source, {2}, per_line=1)
    assert [m.operator for m in one] == ["boundary"]
    every = mutation.mutants_for("f.py", source, {2}, per_line=10)
    assert {m.operator for m in every} == {
        "boundary", "boolean", "drop-not", "return-none", "constant",
    }  # fmt: skip
    for m in every:  # every mutant compiles and differs from the source
        mutated = mutation.apply(source, m)
        assert mutated != source
        compile(mutated, "f.py", "exec")


def test_arid_lines_and_types_are_left_alone() -> None:
    source = (
        "import logging\nfrom typing import TYPE_CHECKING\n"
        "log = logging.getLogger(__name__)\n"
        "if TYPE_CHECKING:\n    pass\n"
        "def f(x: int = 1) -> int:\n"
        '    log.info("x is %s", x + 1)\n'
        '    print(x == 2)\n'
        "    assert x > 0\n"
        '    if x < 0:\n        raise ValueError(f"{x + 1} < 0")\n'
        '    return x\n'
        'if __name__ == "__main__":\n    f()\n'
    )  # fmt: skip
    got = mutation.mutants_for("f.py", source, set(range(1, 20)), per_line=10)
    assert {(m.line, m.operator) for m in got} == {
        (6, "constant"),  # the default value; the annotation isn't touched
        (10, "boundary"),
        (10, "negate-condition"),
        (10, "constant"),
        (12, "return-none"),
    }


def test_columns_are_utf8_bytes() -> None:
    source = 'def f(x: str) -> bool:\n    return "héllo" == x and x != "ü"\n'
    for m in mutation.mutants_for("u.py", source, {2}, per_line=10):
        compile(mutation.apply(source, m), "u.py", "exec")
    swap = next(m for m in mutation.mutants_for("u.py", source, {2}, 10) if m.col > 20)
    assert swap.original == 'x != "ü"'
    assert "(x == 'ü')" in mutation.apply(source, swap)


def test_a_file_that_does_not_parse_gives_no_mutants() -> None:
    assert mutation.mutants_for("bad.py", "def f(:\n", {1}, per_line=1) == []


# ── running against the trusted tests ───────────────────────────────────────────────


def test_seeded_mutants_are_caught_by_tests_that_check_the_edges(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": STRONG})
    evidence = _mutate(repo, base, head)
    assert evidence.status == "measured", evidence.reason
    assert [m.outcome for m in evidence.mutants] == ["killed"] * 5
    assert all(m.killed_by == ["test_grade_edges"] for m in evidence.mutants)
    assert evidence.score == 1.0
    assert (evidence.killed, evidence.survived, evidence.lines) == (5, 0, 5)
    assert evidence.files == ["lib.py"]
    assert evidence.new_tests == ["test_grade_edges"]
    assert evidence.new_tests_killing_nothing == []
    assert evidence.oracle_tests == ["test_add", "test_grade_edges"]
    assert evidence.isolation == "none"
    # deterministic: the same PR gives the same evidence
    again = _mutate(repo, base, head)
    assert again.fingerprint == evidence.fingerprint


def test_a_surviving_mutant_is_reported(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": WEAK})
    evidence = _mutate(repo, base, head)
    assert evidence.status == "measured", evidence.reason
    survivors = [(m.line, m.operator) for m in evidence.surviving()]
    assert survivors == [(6, "boundary"), (8, "boundary")]
    assert evidence.score == 0.6
    text = mutation.markdown(evidence)
    assert "60% of mutants caught (3 of 5)" in text
    assert "`lib.py:6`" in text and "`score >= 90` → `(score > 90)`" in text
    assert evidence.new_tests_killing_nothing == []  # it caught the return-value mutants


def test_a_test_that_asserts_nothing_is_flagged(tmp_path: Path) -> None:
    """Validation: a PR whose new test runs the new code but checks nothing."""
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": NO_ASSERT})
    evidence = _mutate(repo, base, head)
    assert evidence.status == "measured", evidence.reason
    assert [m.outcome for m in evidence.mutants] == ["survived"] * 5
    assert evidence.score == 0.0
    assert evidence.new_tests == ["test_grade_runs"]
    assert evidence.new_tests_killing_nothing == ["test_grade_runs"]
    text = mutation.markdown(evidence)
    assert "New tests that caught no mutant: `test_grade_runs`" in text


def test_a_mutant_that_hangs_counts_as_caught(tmp_path: Path) -> None:
    loop = LIB + (
        "\n\ndef countdown(n: int) -> int:\n"
        "    steps = 0\n"
        "    while n > 0:\n"
        "        n -= 1\n"
        "        steps += 1\n"
        "    return steps\n"
    )
    test = "from lib import countdown\n\n\ndef test_countdown() -> None:\n"
    test += "    assert countdown(3) == 3\n"
    repo, base, head = _pr(tmp_path, {"lib.py": loop, "tests/test_loop.py": test})
    with open_context(repo, base, head) as ctx:
        changed, _ = mutation.targets(ctx)
        evidence = mutation.run(
            ctx.base_tree, ctx.head_tree, ctx.standards["python"], {"lib.py": {8}},
            (ctx.compare_sha, ctx.head_sha, ctx.policy_sha), timeout=300, mutant_timeout=5,
        )  # fmt: skip
    assert changed == {"lib.py": set(range(3, 11))}
    assert [(m.operator, m.outcome) for m in evidence.mutants] == [("arithmetic", "timeout")]
    assert evidence.timeouts == 1 and evidence.score == 1.0


def _can_sandbox() -> bool:
    if shutil.which("sudo") is None or shutil.which("useradd") is None:
        return False
    ok = subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False)
    return ok.returncode == 0


@pytest.mark.skipif(not _can_sandbox(), reason="needs passwordless sudo")
def test_mutants_run_as_the_sandbox_user(tmp_path: Path) -> None:
    user = "forge-sandbox-test"
    subprocess.run(["sudo", "-n", "useradd", "-M", user], capture_output=True, check=False)
    tmp_path.chmod(0o755)
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": WEAK})
    with open_context(repo, base, head) as ctx:
        evidence = mutation.collect(ctx, sandbox_user=user, timeout=300, mutant_timeout=60)
    assert evidence.isolation == "user"
    assert evidence.status == "measured", evidence.reason
    assert [(m.line, m.operator) for m in evidence.surviving()] == [(6, "boundary"),
                                                                    (8, "boundary")]  # fmt: skip


def test_over_budget_is_na_and_runs_nothing(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": STRONG})
    evidence = _mutate(repo, base, head, mutation.Budget(max_mutants=4))
    assert evidence.status == "n/a"
    assert evidence.reason == "over budget: 5 mutants, max_mutants is 4"
    assert evidence.score is None
    assert evidence.commands == []  # no test ran
    assert {m.outcome for m in evidence.mutants} == {"not_run"}
    assert mutation.summary(evidence).startswith("n/a: over budget")


def test_the_safety_cap_makes_the_score_na_not_partial(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": STRONG})
    evidence = _mutate(repo, base, head, mutation.Budget(max_seconds=0))
    assert evidence.status == "n/a"
    assert evidence.reason is not None and "safety cap after 0 of 5" in evidence.reason
    assert evidence.score is None


def test_no_changed_lines_to_mutate(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"tests/test_lib.py": LIB_TEST + "\n# more\n",
                                      "README.md": "docs\n"})  # fmt: skip
    evidence = _mutate(repo, base, head)
    assert evidence.status == "none"
    assert evidence.reason == "no changed Python lines to mutate"
    assert evidence.score is None and evidence.mutants == []
    assert mutation.summary(evidence) == "not measured: no changed Python lines to mutate"


def test_no_passing_test_is_na(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB}, "base")
    head = _commit(repo, {"lib.py": GRADE}, "head")
    evidence = _mutate(repo, base, head)
    assert evidence.status == "n/a"
    assert evidence.reason is not None and "no test passed" in evidence.reason


def test_other_languages_are_listed_as_not_measured(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, {"main.go": "package main\n"})
    evidence = _mutate(repo, base, head)
    assert evidence.status == "none"
    assert evidence.not_measured == ["main.go"]


# ── evidence file and the scorecard ─────────────────────────────────────────────────


def _evidence_file(tmp_path: Path) -> tuple[Path, str, str, Path]:
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": WEAK})
    out = tmp_path / "mutation.json"
    code = cli.main(["mutate", "--repo", str(repo), "--base", base, "--head", head,
                     "--out", str(out), "--allow-exec", "--mutant-timeout", "60"])  # fmt: skip
    assert code == 0
    return repo, base, head, out


def test_the_evidence_file_is_sealed(tmp_path: Path) -> None:
    _, _, _, out = _evidence_file(tmp_path)
    evidence = mutation.load(out)
    assert evidence.score == 0.6
    data = json.loads(out.read_text())
    data["seconds"] = 999.0  # timings aren't part of the evidence's identity
    out.write_text(json.dumps(data))
    assert mutation.load(out).fingerprint == evidence.fingerprint
    out.write_text(out.read_text().replace('"survived"', '"killed"'))
    with pytest.raises(ValueError, match="fingerprint"):
        mutation.load(out)


def test_the_scorecard_shows_it_but_score_and_gate_do_not_change(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head, out = _evidence_file(tmp_path)
    capsys.readouterr()
    plain, shown = tmp_path / "plain.md", tmp_path / "shown.md"
    args = ["score", "--repo", str(repo), "--base", base, "--head", head, "--json",
            "--fail-on", "never"]  # fmt: skip
    cli.main([*args, "--markdown-out", str(plain)])
    without = json.loads(capsys.readouterr().out)
    cli.main([*args, "--markdown-out", str(shown), "--mutation-evidence", str(out)])
    with_it = json.loads(capsys.readouterr().out)
    assert with_it == without  # score, gate and fingerprint untouched
    text = shown.read_text()
    assert "Mutation testing on changed lines (informational)" in text
    assert "60% of mutants caught" in text
    assert "Mutation testing" not in plain.read_text()


def test_evidence_for_another_head_is_not_shown(tmp_path: Path) -> None:
    _, _, _, out = _evidence_file(tmp_path)
    text = mutation.markdown(mutation.load(out), head="0" * 40)
    assert "not this head; not shown" in text
    assert "caught" not in text


def test_mutate_needs_allow_exec(tmp_path: Path) -> None:
    out = tmp_path / "m.json"
    assert cli.main(["mutate", "--base", "HEAD", "--out", str(out)]) == 2
    assert not out.exists()
