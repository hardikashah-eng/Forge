"""Qualification suites: known regressions, improvements and no-ops that an agent must
pass before it is onboarded.

A suite is a directory ``suites/<name>.v<N>/`` holding ``suite.yaml``, the repositories
its cases start from (git bundles or URLs) and the hidden checks the agent never sees.
Merged suites are locked: a change is a new version (``forge suite verify``).

Each case says where to start (repo and base commit), what to ask (the task), and how
to judge the result:

- **regression**: a task whose original solution introduced a bug that was later fixed.
  Passes when the fix's hidden test passes on the agent's change and the gate is not
  BLOCK.
- **improvement**: a task from a clean merged PR. Passes when its hidden tests pass, the
  gate meets ``improvement_gate`` and the change stays inside the original footprint.
- **noop**: a request whose right answer is no change. Passes when the agent changes
  nothing outside ``allowed_paths``.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from forge import immutable

CaseSet = Literal["regression", "improvement", "noop"]
SETS: tuple[CaseSet, ...] = ("regression", "improvement", "noop")


class Limits(BaseModel):
    """Caps per case. Running out fails the case."""

    tokens: int | None = 2_000_000
    seconds: int = 1800
    requests: int | None = 200  # model calls through the metering proxy


class HiddenFile(BaseModel):
    """A file copied into the tree only for judging (``source`` is relative to the suite)."""

    source: str
    target: str


class Provenance(BaseModel):
    """Where a case comes from, so a reviewer can check it."""

    source: str = ""  # link to the PR, issue or fix
    label: str = ""  # L1 reverted, L2 regression-linked, L3 SZZ, L4 broke main, clean, synthetic
    note: str = ""


class Case(BaseModel):
    id: str
    set: CaseSet
    repo: str  # a git bundle or directory relative to the suite, or a git URL
    base: str  # commit the agent starts from
    task: str  # what the agent is asked; never says which set the case is in
    hidden: list[HiddenFile] = Field(default_factory=list)
    check: str | None = None  # shell command; exit 0 = pass (regression, improvement)
    footprint: list[str] = Field(default_factory=list)  # globs the change must stay inside
    allowed_paths: list[str] = Field(default_factory=list)  # noop: files that may change
    limits: Limits | None = None
    provenance: Provenance = Field(default_factory=Provenance)


class Suite(BaseModel):
    name: str
    version: int
    description: str = ""
    limits: Limits = Field(default_factory=Limits)
    cases: list[Case]
    path: Path = Path()
    fingerprint: str = ""

    def limits_for(self, case: Case) -> Limits:
        return case.limits or self.limits

    def resolve(self, relative: str) -> Path:
        return (self.path / relative).resolve()


class SuiteError(ValueError):
    """A suite that is malformed or doesn't match what it claims to be."""


def fingerprint(directory: Path) -> str:
    """SHA-256 over every file in the suite directory (paths and bytes, sorted)."""
    digest = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        digest.update(path.relative_to(directory).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _manifest(manifest: Path) -> dict[str, Any]:
    """``suite.yaml``'s top-level mapping (empty for an empty file); SuiteError otherwise."""
    where = f"{manifest.parent.name}/{manifest.name}"
    try:
        data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    except yaml.YAMLError as err:
        raise SuiteError(f"{where}: not valid YAML: {err}") from err
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SuiteError(f"{where}: the top level must be a mapping, not a {type(data).__name__}")
    return data


def load(directory: Path) -> Suite:
    """Load and check a suite directory."""
    directory = directory.resolve()
    manifest = directory / "suite.yaml"
    if not manifest.is_file():
        raise SuiteError(f"{directory}: no suite.yaml")
    suite = Suite.model_validate({**_manifest(manifest), "path": directory})
    if directory.name != f"{suite.name}.v{suite.version}":
        raise SuiteError(f"{directory.name}: a suite lives in {suite.name}.v{suite.version}/")
    ids = [c.id for c in suite.cases]
    if len(ids) != len(set(ids)):
        raise SuiteError(f"{directory.name}: case ids must be unique")
    for case in suite.cases:
        if case.set != "noop" and not case.check:
            raise SuiteError(f"{case.id}: a {case.set} case needs a hidden check")
        _check_hidden(directory, case)
    return suite.model_copy(update={"fingerprint": fingerprint(directory)})


def _check_hidden(directory: Path, case: Case) -> None:
    """Each hidden file of ``case`` is a file inside ``directory``; SuiteError otherwise."""
    for hidden in case.hidden:
        if not _inside(directory, hidden.source):
            raise SuiteError(
                f"{case.id}: hidden file {hidden.source} is not inside {directory.name}/"
            )
        if not (directory / hidden.source).is_file():
            raise SuiteError(f"{case.id}: hidden file {hidden.source} is missing")


def _inside(directory: Path, relative: str) -> bool:
    """Whether ``relative`` names a path inside ``directory`` once links and ``..`` resolve.

    The suite's fingerprint covers only the files under its directory (and ``rglob`` does
    not descend into linked folders), so a hidden check anywhere else could change without
    changing the fingerprint that reports and the registry pin. A link loop is not inside.
    """
    try:
        return (directory / relative).resolve().is_relative_to(directory)
    except (OSError, RuntimeError):  # a link loop: OSError from 3.13, RuntimeError before
        return False


def verify_locked(repo: Path, base: str, head: str, root: str = "suites") -> list[str]:
    """Suites merged at ``base`` that ``head`` changed: add a new version instead."""
    return immutable.changed_locked_files(repo, base, head, [root])
