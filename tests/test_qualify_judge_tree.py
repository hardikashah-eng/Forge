"""The qualification judge sees the agent's commit byte for byte, whatever its attributes say.

`git archive` obeys `.gitattributes` (the tree's own and `.git/info/attributes`, which the
agent can write without it showing in the patch) and runs filter drivers from the repo's
config, so the tree the hidden check ran on could differ from the patch that was scored.
"""

import os
import subprocess
from pathlib import Path

import pytest

from forge import qualify
from forge.suite import Case, HiddenFile, Suite
from forge.testrun import Sandbox

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True, env={**os.environ, **GIT_ENV})  # fmt: skip
    return proc.stdout.strip()


def _repo(tmp_path: Path, files: dict[str, str], subject: str = "change") -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", subject)
    return repo, _git(repo, "rev-parse", "HEAD")


def _hidden() -> list[HiddenFile]:
    return [HiddenFile(source="hidden_check.sh", target="checks/hidden.sh")]


def _judge(tmp_path: Path, repo: Path, head: str, check: str) -> tuple[int, Path]:
    """Run ``check`` the way the judge does; returns its exit code and the judged tree."""
    suite_dir = tmp_path / "suite"
    suite_dir.mkdir()
    (suite_dir / "hidden_check.sh").write_text("exit 0\n", encoding="utf-8")
    suite = Suite(name="judge", version=1, cases=[], path=suite_dir)
    case = Case(id="c", set="regression", repo=".", base=head, task="", check=check,
                hidden=_hidden())  # fmt: skip
    home = tmp_path / "home"
    home.mkdir()
    judge = tmp_path / "judge"
    code = qualify._judge_check(case, suite, repo, head, judge, Sandbox(None, timeout=60),
                                home, tmp_path / "check.log")  # fmt: skip
    return code, judge


# ── fixed: these failed on main ─────────────────────────────────────────────────────


def test_export_ignore_in_the_tree_does_not_hide_files(tmp_path: Path) -> None:
    repo, head = _repo(tmp_path, {".gitattributes": "/tests export-ignore\n",
                                  "tests/helpers.py": "X = 1\n", "app.py": "Y = 2\n"})  # fmt: skip
    code, judge = _judge(tmp_path, repo, head, "test -f tests/helpers.py")
    assert code == 0
    assert (judge / "tests" / "helpers.py").read_text() == "X = 1\n"


def test_export_subst_does_not_rewrite_the_judged_code(tmp_path: Path) -> None:
    # On main the placeholder became a newline plus the commit subject: code the agent
    # chose that the patch never showed.
    line = "# $Format:%n%s$\n"
    repo, head = _repo(tmp_path, {".gitattributes": "app.py export-subst\n", "app.py": line},
                       subject="import os")  # fmt: skip
    code, judge = _judge(tmp_path, repo, head, "true")
    assert code == 0
    assert (judge / "app.py").read_text() == line


def test_attributes_written_outside_the_patch_are_ignored(tmp_path: Path) -> None:
    repo, head = _repo(tmp_path, {"src/fix.py": "FIXED = True\n"})
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("src/** export-ignore\n")
    code, judge = _judge(tmp_path, repo, head, "test -f src/fix.py")
    assert code == 0
    assert (judge / "src" / "fix.py").is_file()


def test_filter_drivers_in_the_repo_config_do_not_run(tmp_path: Path) -> None:
    repo, head = _repo(tmp_path, {"a.txt": "committed\n"})
    marker = tmp_path / "filter-ran"
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("* filter=probe\n")
    _git(repo, "config", "filter.probe.smudge", f"touch '{marker}'; tr a-z A-Z")
    code, judge = _judge(tmp_path, repo, head, "true")
    assert code == 0
    assert not marker.exists()
    assert (judge / "a.txt").read_text() == "committed\n"


def test_a_full_qualify_run_judges_files_the_tree_export_ignores(tmp_path: Path) -> None:
    """End to end: a repo that keeps its tests out of release tarballs."""
    files = {".gitattributes": "/tests export-ignore\n", "tests/helpers.py": "X = 1\n",
             "app.py": "Y = 1\n"}  # fmt: skip
    source, base = _repo(tmp_path, files)
    suite_dir = tmp_path / "suite"
    suite_dir.mkdir()
    (suite_dir / "hidden_check.sh").write_text("exit 0\n", encoding="utf-8")
    suite = Suite(name="judge", version=1, cases=[], path=suite_dir)
    case = Case(id="tests-kept", set="regression", repo=str(source), base=base,
                task="change app.py", check="test -f tests/helpers.py",
                hidden=_hidden())  # fmt: skip
    agent = qualify.AgentSpec(name="edit", version="1", command="echo 'Y = 2' > app.py")
    work, out = tmp_path / "work", tmp_path / "out"
    work.mkdir()
    result = qualify.run_case(suite, case, agent, Sandbox(None, timeout=60), work, out,
                              None, qualify.Thresholds(require_isolation=False), [])  # fmt: skip
    assert result.changed_files == ["app.py"]
    assert result.check_exit == 0
    assert not any("hidden check failed" in r for r in result.reasons)


# ── kept: these passed on main too ──────────────────────────────────────────────────


def test_modes_links_and_submodules_are_kept(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path, {"run.sh": "echo hi\n", "data/a.txt": "a\n"})
    (repo / "run.sh").chmod(0o755)
    (repo / "link.txt").symlink_to("data/a.txt")
    _git(repo, "add", "-A")
    sub = "1" * 40
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{sub},vendor/lib")
    _git(repo, "commit", "-q", "-m", "more")
    head = _git(repo, "rev-parse", "HEAD")
    code, judge = _judge(tmp_path, repo, head, "./run.sh && test -L link.txt")
    assert code == 0
    assert os.access(judge / "run.sh", os.X_OK)
    assert not os.access(judge / "data" / "a.txt", os.X_OK)
    assert os.readlink(judge / "link.txt") == "data/a.txt"
    assert (judge / "link.txt").read_text() == "a\n"
    assert (judge / "vendor" / "lib").is_dir()
    assert not any((judge / "vendor" / "lib").iterdir())


def test_hidden_files_replace_the_agents_copy(tmp_path: Path) -> None:
    repo, head = _repo(tmp_path, {"checks/hidden.sh": "exit 1\n"})
    code, judge = _judge(tmp_path, repo, head, "sh checks/hidden.sh")
    assert code == 0
    assert (judge / "checks" / "hidden.sh").read_text() == "exit 0\n"


def test_names_that_are_not_utf8_are_written(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path, {"a.txt": "a\n"})
    name = os.fsencode(repo) + b"/caf\xe9.txt"
    with open(name, "wb") as handle:
        handle.write(b"latin-1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "latin-1 name")
    head = _git(repo, "rev-parse", "HEAD")
    code, judge = _judge(tmp_path, repo, head, "true")
    assert code == 0
    with open(os.fsencode(judge) + b"/caf\xe9.txt", "rb") as handle:
        assert handle.read() == b"latin-1\n"


def test_an_unknown_revision_is_an_error(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path, {"a.txt": "a\n"})
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        _judge(tmp_path, repo, "0" * 40, "true")
