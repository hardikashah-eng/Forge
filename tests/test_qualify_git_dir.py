"""`forge agent qualify` must not run programs the agent named in its checkout's ``.git``.

The agent can write all of ``.git`` while it runs; Forge then runs git there as itself
(``_commit_change``, the patch, the judge's tree, the scorecard). Each case below has the
agent leave a program in ``.git`` that appends to a marker file when git runs it; the
agent itself never runs it, so a marker means Forge did.
"""

import os
import shlex
import sys
from pathlib import Path

import pytest

from forge import qualify, suite
from forge.testrun import Sandbox

EXAMPLE = Path(__file__).resolve().parent.parent / "suites" / "example.v1"
LOOSE = qualify.Thresholds(require_isolation=False)


def _run(tmp_path: Path, setup: str, case_index: int = 1) -> qualify.CaseResult:
    """Run ``setup`` as the agent on one example case (default: the improvement case)."""
    loaded = suite.load(EXAMPLE)
    command = f"{setup}; echo 'EXTRA = 1' >> calc.py"
    agent = qualify.AgentSpec(name="git-dir-agent", version="1", command=command)
    return qualify.run_case(loaded, loaded.cases[case_index], agent, Sandbox(None, 600),
                            tmp_path / "work", tmp_path / "out", None, LOOSE, [])  # fmt: skip


def _program(mark: Path, label: str) -> str:
    """A shell command that records ``label`` in ``mark`` and passes stdin through."""
    return f"sh -c 'echo {label} >> {shlex.quote(str(mark))}; cat'"


def _ran(mark: Path) -> list[str]:
    return mark.read_text().split() if mark.exists() else []


@pytest.mark.parametrize(
    ("label", "setup"),
    [
        ("clean", "git config filter.x.clean {prog}; echo '* filter=x' > .git/info/attributes"),
        ("smudge", "git config filter.y.smudge {prog}; echo '* filter=y' > .git/info/attributes"),
        ("fsmonitor", "git config core.fsmonitor {prog}"),
    ],
)
def test_programs_the_agent_names_in_git_config_do_not_run(
    tmp_path: Path, label: str, setup: str
) -> None:
    mark = tmp_path / "mark"
    result = _run(tmp_path, setup.format(prog=shlex.quote(_program(mark, label))))
    assert _ran(mark) == []
    assert result.changed_files == ["calc.py"]  # the agent's change is still judged


def test_a_hook_the_agent_leaves_does_not_run_when_forge_commits(tmp_path: Path) -> None:
    mark = tmp_path / "mark"
    hook = shlex.quote(f"#!/bin/sh\necho hook >> {shlex.quote(str(mark))}\n")
    setup = f"printf %s {hook} > .git/hooks/pre-commit; chmod +x .git/hooks/pre-commit"
    result = _run(tmp_path, setup, case_index=2)  # the no-op case: commit, no judge
    assert _ran(mark) == []
    assert result.changed_files == ["calc.py"]


def test_a_swapped_git_dir_is_refused_not_used(tmp_path: Path) -> None:
    mark = tmp_path / "mark"
    elsewhere = tmp_path / "elsewhere.git"
    hook = shlex.quote(f"#!/bin/sh\necho hook >> {shlex.quote(str(mark))}\n")
    setup = (
        f"mv .git {shlex.quote(str(elsewhere))} && ln -s {shlex.quote(str(elsewhere))} .git"
        f" && printf %s {hook} > .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit"
    )
    result = _run(tmp_path, setup, case_index=2)
    assert _ran(mark) == []
    assert not result.passed
    assert any("replaced .git" in reason for reason in result.reasons)


def test_the_restored_config_is_written_in_place_not_through_a_link(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git" / "info").mkdir(parents=True)
    (repo / ".git" / "hooks").mkdir()
    (repo / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    (repo / ".git" / "info" / "attributes").write_text("* filter=x\n")
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched\n")
    (repo / ".git" / "config").symlink_to(outside)

    assert qualify._distrust_git_dir(repo, b"[core]\n\tbare = false\n") is None
    assert outside.read_text() == "untouched\n"
    assert not (repo / ".git" / "config").is_symlink()
    assert (repo / ".git" / "config").read_bytes() == b"[core]\n\tbare = false\n"
    assert list((repo / ".git" / "hooks").iterdir()) == []
    assert list((repo / ".git" / "info").iterdir()) == []


@pytest.fixture(autouse=True)
def _this_python_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """The example's hidden checks run ``python -m pytest``: make that this interpreter."""
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}")
