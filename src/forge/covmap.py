"""Per-test coverage map from the sandbox test run (backlog FRG-06a, Python first).

Which lines of the PR's code does each test execute? Forge runs the tests the way
``forge tests run`` does (the target branch's tests and runner config, the PR's new tests
too, trusted setup and test commands, optionally as the sandbox user) with a small pytest
plugin loaded (``forge/_covmap_plugin.py``). The plugin records, per test node id, the
lines of the tree that ran from the test's setup to its teardown, and the lines that ran
outside any test (imports, collection, fixtures wider than one test).

The map is **evidence, never a gate**. Two things read it:

- ``forge mutate`` runs each mutant against only the tests that execute its line;
- the fluff measure (FRG-06c/d) reads which added lines a test executes.

Determinism: the map holds node ids, files and line numbers only, sorted, with paths
relative to the repo; test files and test-runner config are left out (tests are the
oracle, not the code under test). The test process runs with ``PYTHONHASHSEED=0``.
Timings are left out of the fingerprint, so the same PR gives the same fingerprint.

Limits: code that runs in another process (a subprocess, a forked worker, a server the
tests start) isn't traced; tests that start one are marked ``spawned``, and a process
started outside any test makes the map unusable for test selection.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from forge import __version__, globs, testrun
from forge.standards import Standards
from forge.tests_network import NetworkPolicy, SandboxRecord, seal_payload

if TYPE_CHECKING:
    from forge.context import Context

Status = Literal["measured", "n/a", "none"]
PLUGIN = "forge_covmap_plugin"  # module name the test process imports
_SOURCE = Path(__file__).with_name("_covmap_plugin.py")


class TestLines(BaseModel):
    """One test (a pytest node id; each parameter case is its own) and the lines it ran."""

    node_id: str
    name: str  # normalized as in test evidence, e.g. ``TestGrade.test_edges``
    outcome: testrun.Outcome
    spawned: bool = False  # started another process, whose lines aren't traced
    lines: dict[str, list[int]] = Field(default_factory=dict)  # file -> sorted lines


class CoverageMap(BaseModel):
    """Which repo lines each test executes, from one instrumented head test run."""

    forge_version: str = __version__
    base: str
    head: str
    policy_revision: str
    language: str = "python"
    python: str | None = None  # of the test process
    tracer: str | None = None  # sys.monitoring (3.12+) or settrace
    status: Status
    reason: str | None = None
    isolation: testrun.Isolation = "none"
    tool: str | None = None
    commands: list[str] = Field(default_factory=list)
    tests: list[TestLines] = Field(default_factory=list)  # sorted by node id
    shared: dict[str, list[int]] = Field(default_factory=dict)  # ran outside any test
    spawned_outside_tests: bool = False
    unmapped: list[str] = Field(default_factory=list)  # reported by the runner, no record
    changed_lines: int = 0  # added or modified Python source lines in the PR
    changed_executed: int = 0  # of those, executed by at least one test
    not_measured: list[str] = Field(default_factory=list)  # changed code in other languages
    seconds: float = 0
    baseline_seconds: float | None = None  # the same run without the plugin (--overhead)
    # The network isolation the tests ran under (as in `forge tests run`'s evidence);
    # None: run without a network policy, as before it existed.
    sandbox: SandboxRecord | None = None
    fingerprint: str = ""

    def seal(self) -> CoverageMap:
        """Return a copy with the fingerprint of its contents (timings excluded)."""
        payload = self.model_dump(mode="json", exclude={"fingerprint", "seconds",
                                                         "baseline_seconds"})  # fmt: skip
        seal_payload(payload)
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return self.model_copy(update={"fingerprint": digest})

    def executed(self) -> dict[str, set[int]]:
        """Lines at least one test executes, by file."""
        out: dict[str, set[int]] = {}
        for test in self.tests:
            for path, lines in test.lines.items():
                out.setdefault(path, set()).update(lines)
        return out

    def covering(self, path: str, lines: Iterable[int]) -> list[str]:
        """Node ids of the tests that execute any of these lines of ``path``."""
        wanted = set(lines)
        return [t.node_id for t in self.tests if wanted & set(t.lines.get(path, ()))]

    def runs_outside_tests(self, path: str, lines: Iterable[int]) -> bool:
        """Whether any of these lines ran outside a test (on import, in a wide fixture)."""
        return bool(set(lines) & set(self.shared.get(path, ())))

    def overhead(self) -> float | None:
        """Instrumented run time over plain run time, when both were measured."""
        if not self.baseline_seconds:
            return None
        return round(self.seconds / self.baseline_seconds, 2)


# ── the plugin ──────────────────────────────────────────────────────────────────────


def install_plugin(work: Path) -> Path:
    """Copy the plugin into ``work`` (readable by the sandbox user); returns its folder."""
    folder = work / "forge-covmap-plugin"
    folder.mkdir(exist_ok=True)
    target = folder / f"{PLUGIN}.py"
    target.write_bytes(_SOURCE.read_bytes())
    folder.chmod(0o755)
    target.chmod(0o644)
    return folder


def plugin_env(
    plugin: Path, out: Path, root: Path | None = None, select: Path | None = None
) -> dict[str, str]:
    """Environment that loads the plugin: trace into ``out`` when ``root`` is given,
    and run only the node ids listed in ``select``."""
    env = {"PYTHONPATH": str(plugin), "PYTEST_PLUGINS": PLUGIN, "FORGE_COVMAP_OUT": str(out)}
    if root is not None:
        env.update(FORGE_COVMAP_ROOT=str(root), PYTHONHASHSEED="0")
    if select is not None:
        env["FORGE_COVMAP_SELECT"] = str(select)
    return env


def write_selection(path: Path, node_ids: Iterable[str]) -> Path:
    """Write the node ids a run should keep (read by the plugin)."""
    path.write_text(json.dumps(sorted(set(node_ids))), encoding="utf-8")
    path.chmod(0o644)
    return path


def read_records(out: Path) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """(per-test records, the session record or None) from the plugin's output file.

    A line that doesn't parse (a run killed mid-write) is skipped.
    """
    tests: list[dict[str, Any]] = []
    session: dict[str, Any] | None = None
    if not out.is_file():
        return tests, None
    for line in out.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        if record.get("session"):
            session = record
        elif isinstance(record.get("test"), str):
            tests.append(record)
    return tests, session


# ── building the map ────────────────────────────────────────────────────────────────


def name_of(node_id: str) -> str:
    """A node id's test name, spelled as test evidence spells it (see testrun._junit).

    The parameter part goes first: it can hold ``::`` and brackets of its own
    (``test_x[std::vector]``). Class and function names are identifiers, so the first
    ``[`` after the file part starts it; the file part itself may hold brackets.
    """
    path, sep, rest = node_id.partition("::")
    if sep:
        node_id = f"{path}{sep}{rest.partition('[')[0]}"
    parts = node_id.split("::")
    name = parts[-1]
    for part in reversed(parts[1:-1]):  # enclosing Test classes, innermost first
        if not part.startswith("Test"):
            break
        name = f"{part}.{name}"
    return testrun.normalize(name)


def measured_file(tree: Path, standards: Standards, rel: str) -> bool:
    """Whether a file's lines belong in the map: Python code in the repo, not tests."""
    parts = Path(rel).parts
    if not rel.endswith(".py") or Path(rel).is_absolute() or ".." in parts:
        return False  # the record comes from the PR's process: stay inside the tree
    if not (tree / rel).is_file():
        return False
    tests = standards.tests
    return not (
        globs.match_any(rel, tests.paths)
        or globs.match_any(rel, tests.trusted_paths())
        or globs.match_any(rel, testrun.RUNNER_CONFIG)
    )


def _lines(
    raw: Any, keep: dict[str, bool], tree: Path, standards: Standards
) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    if not isinstance(raw, dict):
        return out
    for rel, lines in raw.items():
        if not isinstance(rel, str) or not isinstance(lines, list):
            continue
        if rel not in keep:
            keep[rel] = measured_file(tree, standards, rel)
        if keep[rel]:
            out.setdefault(rel, set()).update(
                n
                for n in lines
                if type(n) is int and n > 0  # not bool, not float
            )
    return out


def _sorted(lines: dict[str, set[int]]) -> dict[str, list[int]]:
    return {path: sorted(lines[path]) for path in sorted(lines) if lines[path]}


_RANK: dict[str, int] = {"passed": 0, "skipped": 1, "failed": 2}


def _outcome(value: Any) -> testrun.Outcome:
    if value == "passed":
        return "passed"
    return "skipped" if value == "skipped" else "failed"


def assemble(
    records: list[dict[str, Any]],
    session: dict[str, Any] | None,
    tree: Path,
    standards: Standards,
) -> tuple[list[TestLines], dict[str, list[int]]]:
    """(tests sorted by node id, lines run outside tests) from the plugin's records.

    A node id recorded twice (a rerun plugin) gets the union of its lines and its worst
    outcome.
    """
    keep: dict[str, bool] = {}
    merged: dict[str, tuple[testrun.Outcome, bool, dict[str, set[int]]]] = {}
    for record in records:
        node = str(record["test"])
        outcome = _outcome(record.get("outcome"))
        lines = _lines(record.get("lines"), keep, tree, standards)
        spawned = bool(record.get("spawned"))
        if node in merged:
            before, was_spawned, have = merged[node]
            outcome = outcome if _RANK[outcome] > _RANK[before] else before
            spawned = spawned or was_spawned
            for path, extra in lines.items():
                have.setdefault(path, set()).update(extra)
            lines = have
        merged[node] = (outcome, spawned, lines)
    tests = [
        TestLines(
            node_id=node, name=name_of(node), outcome=outcome, spawned=spawned, lines=_sorted(lines)
        )  # fmt: skip
        for node, (outcome, spawned, lines) in sorted(merged.items())
    ]
    shared = _sorted(_lines(session.get("lines") if session else None, keep, tree, standards))
    return tests, shared


def fill(
    cmap: CoverageMap,
    out: Path,
    run: testrun.Run,
    tree: Path,
    standards: Standards,
    timeout: int,
) -> CoverageMap:
    """Fill a map from one instrumented run: its plugin output and its test report."""
    records, session = read_records(out)
    cmap.tests, cmap.shared = assemble(records, session, tree, standards)
    if session is not None:
        cmap.python = str(session.get("python") or "") or None
        cmap.tracer = str(session.get("tracer") or "") or None
        cmap.spawned_outside_tests = bool(session.get("spawned"))
    mapped = {t.name for t in cmap.tests}
    cmap.unmapped = sorted({r.name for r in run.results} - mapped)
    if run.exit_code == 124 and session is None:
        cmap.status = "n/a"
        cmap.reason = (f"the test run timed out after {timeout}s; {len(cmap.tests)} test(s) "
                       "were mapped before it stopped")  # fmt: skip
    elif session is None:
        cmap.status = "n/a"
        cmap.reason = ("the coverage plugin didn't report: the test command may not run "
                       f"pytest in this process (exit {run.exit_code})")  # fmt: skip
    elif session.get("lost"):
        cmap.status = "n/a"
        cmap.reason = "another tool replaced the tracer during the run (sys.settrace)"
    elif not cmap.tests:
        cmap.status = "none"
        cmap.reason = "no tests ran"
    else:
        cmap.status = "measured"
    return cmap


def count_changed(cmap: CoverageMap, changed: dict[str, set[int]]) -> None:
    """Record how many of the PR's changed source lines a test executes."""
    executed = cmap.executed()
    cmap.changed_lines = sum(len(lines) for lines in changed.values())
    cmap.changed_executed = sum(
        len(lines & executed.get(path, set())) for path, lines in changed.items()
    )


# ── running ─────────────────────────────────────────────────────────────────────────


def run(
    base_tree: Path,
    head_tree: Path,
    standards: Standards,
    shas: tuple[str, str, str],
    changed: dict[str, set[int]] | None = None,
    sandbox_user: str | None = None,
    timeout: int = 1800,
    overhead: bool = False,
    not_measured: list[str] | None = None,
    network: NetworkPolicy | None = None,
) -> CoverageMap:
    """Run the trusted tests at head once with the plugin and return the sealed map.

    ``changed`` maps changed Python source files to their added or modified lines (for
    ``changed_executed``). With ``overhead``, the tests also run once without the plugin
    first, and both timings are recorded (outside the fingerprint). ``network`` runs
    them in the hardened sandbox ``forge tests run`` uses (no network for the tests);
    None keeps the old behaviour.
    """
    base_sha, head_sha, policy_sha = shas
    sandbox = testrun.Sandbox(sandbox_user, timeout, network)
    cmap = CoverageMap(base=base_sha, head=head_sha, policy_revision=policy_sha,
                       status="n/a", isolation=sandbox.isolation,
                       not_measured=list(not_measured or []))  # fmt: skip
    cmap.sandbox = sandbox.record()
    with tempfile.TemporaryDirectory(prefix="forge-covmap-") as tmp:
        work = Path(tmp)
        if sandbox_user:
            work.chmod(0o755)
        try:
            _run(cmap, base_tree, head_tree, standards, sandbox, work, timeout, overhead)
        finally:
            if sandbox_user:  # give the scratch space back so it can be removed
                sandbox.reclaim(work)
    count_changed(cmap, changed or {})
    return cmap.seal()


def _run(
    cmap: CoverageMap,
    base_tree: Path,
    head_tree: Path,
    standards: Standards,
    sandbox: testrun.Sandbox,
    work: Path,
    timeout: int,
    overhead: bool,
) -> None:
    tree = work / "tree"
    testrun.prepare(base_tree, head_tree, tree, standards)
    tool = testrun.detect_tool(tree, "python", standards)
    cmap.tool = tool
    sandbox.begin(tool)
    cmap.sandbox = sandbox.record()
    if sandbox.refused:
        cmap.reason = sandbox.refused
        return
    if tool is None or tool not in testrun.DEFAULTS:
        cmap.reason = "no Python test runner configured"
        return
    if tool != "pytest":
        cmap.reason = f"per-test coverage needs pytest; the test runner here is {tool}"
        return
    setup, command = testrun.DEFAULTS[tool]
    setup = standards.tests.setup if standards.tests.setup is not None else setup
    command = standards.tests.run or command
    cmap.commands = [*setup, command]
    home = work / "home"
    home.mkdir()
    for path in (tree, home):
        sandbox.own(path)
    for step in setup:
        code = sandbox.run(step, tree, home, phase="setup")
        if code != 0:
            cmap.reason = f"setup failed ({code}): {step}"
            cmap.sandbox = sandbox.record()
            return
    cmap.sandbox = sandbox.record()
    plugin = install_plugin(work)
    if overhead:
        plain = work / "report-plain"
        plain.mkdir()
        sandbox.own(plain)
        started = time.monotonic()
        sandbox.run(command.replace("{report}", str(plain)), tree, home)
        cmap.baseline_seconds = round(time.monotonic() - started, 2)
    report = work / "report"
    report.mkdir()
    sandbox.own(report)
    out = report / "coverage.jsonl"
    started = time.monotonic()
    result = testrun.Run(language="python", tree="head", tool=tool, commands=cmap.commands,
                         isolation=sandbox.isolation, ran=False)  # fmt: skip
    result.exit_code = sandbox.run(command.replace("{report}", str(report)), tree, home,
                                   extra_env=plugin_env(plugin, out, root=tree))  # fmt: skip
    cmap.seconds = round(time.monotonic() - started, 2)
    sandbox.reclaim(report)
    testrun.read_report(result, tool, report)
    fill(cmap, out, result, tree, standards, timeout)


def targets(ctx: Context) -> tuple[dict[str, set[int]], list[str]]:
    """(changed Python source files -> their added or modified lines, other changed code).

    Test files and test-runner config are never mutated: they are the oracle.
    """
    out: dict[str, set[int]] = {}
    other: list[str] = []
    python = ctx.standards.get("python")
    for path in ctx.changed:
        language = ctx.language_of(path)
        if language is None:
            continue
        if language != "python" or python is None:
            other.append(path)
            continue
        if not path.endswith(".py") or globs.match_any(path, testrun.RUNNER_CONFIG):
            continue
        tests = python.tests
        if globs.match_any(path, tests.paths) or globs.match_any(path, tests.trusted_paths()):
            continue
        added, _ = ctx.line_changes(path)
        if added:
            out[path] = added
    return out, sorted(other)


def collect(
    ctx: Context,
    sandbox_user: str | None = None,
    timeout: int = 1800,
    overhead: bool = False,
    network: NetworkPolicy | None = None,
) -> CoverageMap:
    """The coverage map for the PR a scoring context describes."""
    changed, other = targets(ctx)
    return run(
        ctx.base_tree, ctx.head_tree, ctx.standards["python"],
        (ctx.compare_sha, ctx.head_sha, ctx.policy_sha), changed=changed,
        sandbox_user=sandbox_user, timeout=timeout, overhead=overhead, not_measured=other,
        network=network,
    )  # fmt: skip


def load(path: Path) -> CoverageMap:
    """Read a coverage map from a file, refusing it if its fingerprint doesn't match."""
    cmap = CoverageMap.model_validate_json(path.read_text(encoding="utf-8"))
    if cmap.seal().fingerprint != cmap.fingerprint:
        raise ValueError(f"{path}: coverage map fingerprint doesn't match its contents")
    return cmap


def summary(cmap: CoverageMap) -> str:
    """One line: what was mapped, or why nothing was."""
    if cmap.status != "measured":
        return f"{'not measured' if cmap.status == 'none' else 'n/a'}: {cmap.reason}"
    files = {path for t in cmap.tests for path in t.lines}
    lines = sum(len(v) for v in cmap.executed().values())
    text = (f"{len(cmap.tests)} test(s) mapped to {lines} line(s) in {len(files)} file(s)"
            f" ({cmap.tracer}, Python {cmap.python})")  # fmt: skip
    if cmap.changed_lines:
        text += f"; {cmap.changed_executed} of {cmap.changed_lines} changed line(s) executed"
    ratio = cmap.overhead()
    if ratio is not None:
        text += f"; overhead {ratio:.2f}x ({cmap.baseline_seconds}s plain, {cmap.seconds}s mapped)"
    return text
