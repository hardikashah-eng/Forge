"""``forge suite mine``: qualification cases mined from a repository's merged history.

A merged PR becomes an **improvement** case when its own tests prove the change:

- it changes code and tests in the same PR;
- its test files, copied onto the tree before the PR, **fail** there, and **pass** on the
  merged tree (checked by running them, ``runs`` times each, so flaky tests are dropped);
- optionally, it had a human review comment (``reviewed``), so it was looked at, not
  rubber-stamped.

The PR's tests become the hidden check, its non-test files the footprint, and its message
the task. The case starts from the commit before the PR, which ``forge agent qualify``
checks out with every later commit removed. See docs/suite-mine.md.

Mining runs the repository's tests, so run it where running that code is safe.
"""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from forge import gitutil, globs, outcomes
from forge.testrun import Sandbox

DEFAULT_TESTS = ["tests/**", "**/test_*.py", "**/*_test.py", "**/*_test.go", "**/*.test.ts"]
DEFAULT_COMMAND = "python -m pytest -q -p no:cacheprovider {tests}"
DOCS = ("*.md", "*.rst", "*.txt", "docs/**", ".github/**")

# Runs the check command in a tree; returns its exit code.
Runner = Callable[[str, Path], int]


class Candidate(BaseModel):
    sha: str
    parent: str
    pr: str  # "#123" or ""
    title: str
    message: str
    tests: list[str]
    code: list[str]


class Rejected(BaseModel):
    sha: str
    pr: str
    reason: str


class Mined(BaseModel):
    cases: list[Candidate] = Field(default_factory=list)
    rejected: list[Rejected] = Field(default_factory=list)
    scanned: int = 0


def sandbox_runner(sandbox: Sandbox, home: Path) -> Runner:
    """The default runner: the check command in the tree, through the test sandbox."""

    def run(command: str, tree: Path) -> int:
        sandbox.own(tree)
        try:
            return sandbox.run(command, tree, home)
        finally:
            sandbox.reclaim(tree)

    return run


class ReviewedFileError(ValueError):
    """A ``--reviewed`` file that can't be read, naming the file and, for a bad row, its line."""


def load_reviewed(path: Path) -> set[str]:
    """PR numbers with at least one human review comment, one JSON object per line
    (``{"pr": 123}`` or ``{"pr": "#123"}``), e.g. exported from the platform's API.

    Raises ``ReviewedFileError`` naming the file (and the line, for a row that isn't a JSON
    object with a ``pr`` number), rather than skipping it: a dropped row would silently turn
    a reviewed PR into a "no human review comment" rejection."""
    reviewed: set[str] = set()
    for number, line in enumerate(_read_reviewed(path).splitlines(), start=1):
        if line.strip():
            reviewed.add(f"#{_reviewed_row(path, number, line)}")
    return reviewed


def _read_reviewed(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ReviewedFileError(f"{path}: cannot read the reviewed-PR list: {exc}") from exc


def _reviewed_row(path: Path, number: int, line: str) -> str:
    """The PR number's digits from one row of the ``--reviewed`` file."""
    try:
        row = json.loads(line)
    except ValueError as exc:  # json.JSONDecodeError
        raise ReviewedFileError(f"{path}:{number}: not valid JSON ({exc})") from exc
    if not isinstance(row, dict) or "pr" not in row:
        raise ReviewedFileError(f'{path}:{number}: expected an object like {{"pr": 123}}')
    value = _pr_number(row["pr"])
    if value is None:
        raise ReviewedFileError(
            f'{path}:{number}: "pr" must be a PR number like 123 or "#123", '
            f"not {json.dumps(row['pr'])}"
        )
    return value


def _pr_number(value: object) -> str | None:
    """The digits of a PR number given as ``123``, ``"123"`` or ``"#123"``; else None."""
    if isinstance(value, bool):  # bool is an int subclass: true would read as PR #True
        return None
    if isinstance(value, int):
        digits = str(value)
    elif isinstance(value, str):
        digits = value.strip().lstrip("#")
    else:
        return None
    return digits if digits.isascii() and digits.isdigit() else None


def candidates(repo: Path, head: str, test_globs: list[str]) -> Iterator[Candidate]:
    """First-parent PRs that change both code and tests, newest first."""
    messages = outcomes._messages(repo, head)
    for pr in reversed(outcomes._first_parent_prs(repo, head)):
        if pr.parent is None:
            continue
        changed = gitutil.changed_files(repo, pr.parent, pr.sha)
        tests = [p for p in changed if globs.match_any(p, test_globs)
                 and gitutil.exists_at(repo, pr.sha, p)]  # fmt: skip
        code = [p for p in changed if p not in tests and not globs.match_any(p, list(DOCS))]
        yield Candidate(sha=pr.sha, parent=pr.parent, pr=pr.number, title=pr.title,
                        message=messages.get(pr.sha, pr.title).strip(), tests=sorted(tests),
                        code=sorted(code))  # fmt: skip


def command_for(template: str, tests: list[str]) -> str:
    return template.replace("{tests}", " ".join(shlex.quote(t) for t in tests))


def _results(runner: Runner, command: str, tree: Path, runs: int) -> set[bool]:
    return {runner(command, tree) == 0 for _ in range(runs)}


def _require_runs(runs: int) -> None:
    """Refuse fewer than one run per tree: with none, nothing is run, no result can say
    "fail" or "flaky", and every candidate would be kept as if its tests proved it."""
    if runs < 1:
        raise ValueError(f"runs must be at least 1, got {runs}: a case needs its tests run")


def check(repo: Path, c: Candidate, command: str, runner: Runner, runs: int = 2) -> str | None:
    """None when the PR's tests fail before it and pass after it, every time; else why not.

    Raises ValueError when ``runs`` is below 1."""
    _require_runs(runs)
    with tempfile.TemporaryDirectory(prefix="forge-mine-") as tmp:
        before = gitutil.export_tree(repo, c.parent, Path(tmp) / "before")
        after = gitutil.export_tree(repo, c.sha, Path(tmp) / "after")
        for path in c.tests:
            (before / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(after / path, before / path)
        passed_before = _results(runner, command, before, runs)
        passed_after = _results(runner, command, after, runs)
    if len(passed_before) > 1 or len(passed_after) > 1:
        return "flaky: the tests gave different results on the same tree"
    if passed_before == {True}:
        return "its tests already pass without the change"
    if passed_after == {False}:
        return "its tests fail on the merged tree"
    return None


def mine(repo: Path, head: str = "HEAD", *, command: str = DEFAULT_COMMAND,
         runner: Runner, test_globs: list[str] | None = None, reviewed: set[str] | None = None,
         limit: int = 20, runs: int = 2, max_tests: int = 20) -> Mined:  # fmt: skip
    """Scan merged PRs newest first until ``limit`` cases are found.

    Raises ValueError when ``runs`` is below 1, before any PR is read."""
    _require_runs(runs)
    result = Mined()
    for c in candidates(repo, gitutil.resolve(repo, head), test_globs or DEFAULT_TESTS):
        if len(result.cases) >= limit:
            break
        result.scanned += 1
        why = None
        if not c.tests or not c.code:
            why = "doesn't change both code and tests"
        elif len(c.tests) > max_tests:
            why = f"changes more than {max_tests} test files"
        elif reviewed is not None and c.pr not in reviewed:
            why = "no human review comment"
        else:
            why = check(repo, c, command_for(command, c.tests), runner, runs)
        if why:
            result.rejected.append(Rejected(sha=c.sha, pr=c.pr, reason=why))
        else:
            result.cases.append(c)
    return result


def _show(repo: Path, sha: str, path: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), "show", f"{sha}:{path}"],
                          capture_output=True, check=True).stdout  # fmt: skip


def _case_id(name: str, c: Candidate) -> str:
    return f"{name}-{c.pr.lstrip('#') if c.pr else c.sha[:10]}"


def write(repo: Path, head: str, result: Mined, out: Path, name: str, version: int,
          command: str, source: str = "") -> Path:  # fmt: skip
    """Write ``<out>/<name>.v<version>/``: suite.yaml, a bundle of the repo and the hidden
    tests. Refuses to overwrite an existing suite, because merged suites are locked."""
    directory = out / f"{name}.v{version}"
    if directory.exists():
        raise FileExistsError(f"{directory} exists; a changed suite is a new version")
    (directory / "repos").mkdir(parents=True)
    sha = gitutil.resolve(repo, head)
    ref = "refs/heads/forge-suite-mine"  # clone reads branches only; removed again below
    gitutil.run_git(repo, "update-ref", ref, sha, "")  # fails if the branch already exists
    try:
        subprocess.run(["git", "-C", str(repo), "bundle", "create", "-q",
                        str(directory / "repos" / f"{name}.bundle"), ref],
                       check=True, capture_output=True)  # fmt: skip
    finally:
        gitutil.run_git(repo, "update-ref", "-d", ref)
    cases = []
    for c in result.cases:
        case_id = _case_id(name, c)
        hidden = []
        for path in c.tests:
            target = directory / "hidden" / case_id / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(_show(repo, c.sha, path))
            hidden.append({"source": f"hidden/{case_id}/{path}", "target": path})
        link = f"{source.rstrip('/')}/pull/{c.pr.lstrip('#')}" if source and c.pr else c.sha
        cases.append({
            "id": case_id, "set": "improvement", "repo": f"repos/{name}.bundle",
            "base": c.parent, "task": c.message + "\n", "hidden": hidden,
            "check": command_for(command, c.tests), "footprint": c.code,
            "provenance": {"source": link, "label": "mined",
                           "note": f"merged as {c.sha[:12]}; tests fail before, pass after"},
        })  # fmt: skip
    manifest = {"name": name, "version": version,
                "description": f"Improvement cases mined from {source or repo.name} by forge "
                               "suite mine. Review each task's text before locking the suite.",
                "cases": cases}  # fmt: skip
    (directory / "suite.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False),
                                          encoding="utf-8")  # fmt: skip
    return directory
