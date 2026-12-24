"""Mutation testing on the lines a PR changed: do the tests notice when those lines break?

Backlog FRG-05. For each Python line the PR added or modified (tests excluded), Forge makes
small, deterministic changes ("mutants": ``<`` becomes ``<=``, ``and`` becomes ``or``, a
condition is negated, a return value becomes ``None``…), runs the tests the way
``forge tests run`` does (the target branch's tests and runner config, the PR's new
tests too) once per mutant, and records which mutants a test caught ("killed") and which
went unnoticed ("survived").

The result is **evidence, never a gate**: it is shown on the scorecard and is not part of
the score, the gate or the scorecard's fingerprint. A later step (FRG-06f) reads
``MutationEvidence.score`` as the confidence behind the fluff measure.

Determinism:

- Mutants come from the standard ``ast`` module of the Python running Forge (recorded as
  ``python``), are ordered by path, line, column and operator, and are limited per line
  by a fixed operator priority. No randomness, no sampling.
- The budget counts mutants, not seconds: a PR with more mutants than ``max_mutants`` is
  ``n/a`` before anything runs. A wall-clock safety cap also makes the result ``n/a``,
  never a partial score.
- Timings and the per-mutant timeout vary by machine, so they are left out of the
  evidence's fingerprint.

What it can't rule out: an *equivalent* mutant (one that doesn't change behaviour) always
survives, so a surviving mutant is a question for the reviewer, not proof of a weak test.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from forge import __version__, covmap, mdtable, testrun
from forge.standards import Standards
from forge.tests_network import NetworkPolicy, SandboxRecord, seal_payload

if TYPE_CHECKING:
    from forge.context import Context

Outcome = Literal["killed", "survived", "timeout", "not_run"]
Status = Literal["measured", "n/a", "none"]
Selection = Literal["coverage", "full"]

# Operators in priority order: when a line has more candidates than ``per_line`` allows,
# the earliest operators win. Boundary and comparison changes come first because they are
# the ones weak tests most often miss.
OPERATORS = (
    "boundary",  # <  <=  >  >=  swapped with their neighbour
    "negate-compare",  # == != is in  swapped with their opposite
    "arithmetic",  # + - * / // % ** (and their augmented forms)
    "boolean",  # and <-> or
    "drop-not",  # not x -> x
    "negate-condition",  # if/while/ternary condition -> not (condition)
    "return-none",  # return x -> return None
    "constant",  # True <-> False, 0 <-> 1
)
_PRIORITY = {name: i for i, name in enumerate(OPERATORS)}

_BOUNDARY: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
}  # fmt: skip
_NEGATE: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is,
    ast.In: ast.NotIn, ast.NotIn: ast.In,
}  # fmt: skip
_ARITH: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult,
    ast.FloorDiv: ast.Mult, ast.Mod: ast.FloorDiv, ast.Pow: ast.Mult,
}  # fmt: skip
# Calls whose lines are "arid": logging and printing, which tests rarely check and which
# Google's mutation system also leaves alone.
_ARID = frozenset({"print", "logging", "logger", "log", "LOG", "LOGGER", "_log", "_logger",
                   "warnings"})  # fmt: skip


class Budget(BaseModel):
    """How much mutation testing one PR may cost. Part of the evidence's fingerprint."""

    max_mutants: int = 50  # more than this: n/a, nothing runs
    per_line: int = 1  # mutants kept per changed line, by operator priority
    max_seconds: int = 900  # wall-clock safety cap; tripping it makes the score n/a


class Mutant(BaseModel):
    """One small change to one changed line, and whether the tests caught it."""

    path: str
    line: int
    col: int
    end_line: int
    end_col: int  # ast positions (UTF-8 byte columns) of the text that is replaced
    operator: str
    original: str  # the replaced text, shortened for display
    replacement: str
    outcome: Outcome = "not_run"
    killed_by: list[str] = Field(default_factory=list)  # tests that failed on this mutant
    # With a coverage map: how many tests ran (0: no test executes this line, so it can't
    # be caught). None: the whole suite ran. Not part of the fingerprint.
    tests_run: int | None = None

    @property
    def key(self) -> str:
        return f"{self.path}:{self.line}:{self.col}:{self.operator}"


class MutationEvidence(BaseModel):
    """Mutation testing of one PR's changed Python lines: informational, never gates."""

    forge_version: str = __version__
    base: str
    head: str
    policy_revision: str
    language: str = "python"
    python: str = f"{sys.version_info.major}.{sys.version_info.minor}"
    budget: Budget = Field(default_factory=Budget)
    status: Status
    reason: str | None = None
    isolation: testrun.Isolation = "none"
    tool: str | None = None
    commands: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)  # changed Python files mutated
    lines: int = 0  # changed lines with at least one mutant
    mutants: list[Mutant] = Field(default_factory=list)
    killed: int = 0
    timeouts: int = 0  # counted as killed
    survived: int = 0
    score: float | None = None  # (killed + timeouts) / (killed + timeouts + survived)
    oracle_tests: list[str] = Field(default_factory=list)  # passed on the unmutated head
    new_tests: list[str] = Field(default_factory=list)  # added by the PR, passed at head
    new_tests_killing_nothing: list[str] = Field(default_factory=list)
    not_measured: list[str] = Field(default_factory=list)  # changed code in other languages
    seconds: float = 0
    mutant_timeout: int = 0
    # How mutants ran: "coverage" (only the tests that execute each mutated line, from a
    # per-test coverage map) or "full" (the whole suite), and why not "coverage". Like
    # timings, not part of the fingerprint: both give the same verdicts.
    test_selection: Selection = "full"
    selection_reason: str | None = None
    coverage_map: str | None = None  # fingerprint of the map used
    # The network isolation the mutants ran under (as in `forge tests run`'s evidence);
    # None: run without a network policy, as before it existed.
    sandbox: SandboxRecord | None = None
    fingerprint: str = ""

    def seal(self) -> MutationEvidence:
        """Return a copy with the fingerprint of its contents (timings and how tests were
        selected excluded)."""
        exclude: Any = {
            "fingerprint": True, "seconds": True, "mutant_timeout": True,
            "test_selection": True, "selection_reason": True, "coverage_map": True,
            "mutants": {"__all__": {"tests_run"}},
        }  # fmt: skip
        payload = self.model_dump(mode="json", exclude=exclude)
        seal_payload(payload)
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return self.model_copy(update={"fingerprint": digest})

    def surviving(self) -> list[Mutant]:
        return [m for m in self.mutants if m.outcome == "survived"]


# ── making mutants ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Site:
    operator: str
    node: ast.AST  # whose source range is replaced
    replacement: str
    line: int  # the line the mutant belongs to (where its replaced text starts)


def _names(node: ast.AST) -> set[str]:
    """Names in a callee: ``self.logger.info`` gives {self, logger, info}."""
    out: set[str] = set()
    while isinstance(node, ast.Attribute):
        out.add(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        out.add(node.id)
    return out


def _arid(stmt: ast.stmt) -> bool:
    """Statements mutation leaves alone: logging, printing, assert and raise."""
    if isinstance(stmt, ast.Assert | ast.Raise):
        return True
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Call)
        and bool(_names(stmt.value.func) & _ARID)
    )


def _guard(test: ast.expr) -> bool:
    """``if TYPE_CHECKING:`` and ``if __name__ == "__main__":`` aren't behaviour."""
    names = {n.id for n in ast.walk(test) if isinstance(n, ast.Name)}
    return bool(names & {"TYPE_CHECKING", "__name__"})


def _expr(node: ast.expr) -> str:
    return f"({ast.unparse(node)})"


def _return_none(stmt: ast.Return, value: ast.expr) -> _Site:
    """``return x`` -> ``return None``, starting on the ``return`` line.

    When the value starts on a later line (``return (`` with the value below it), the
    whole statement is replaced: the mutant then starts on the line it belongs to, so it
    is counted against that line's ``per_line`` limit and reported there, instead of
    taking the slot of the value's first line.
    """
    if value.lineno == stmt.lineno:
        return _Site("return-none", value, "None", stmt.lineno)
    return _Site("return-none", stmt, "return None", stmt.lineno)


def _sites_of(node: ast.AST) -> Iterator[_Site]:
    """The mutations one node offers (not its children)."""
    if isinstance(node, ast.Compare):
        for i, op in enumerate(node.ops):
            for operator, table in (("boundary", _BOUNDARY), ("negate-compare", _NEGATE)):
                if type(op) in table:
                    new = copy.deepcopy(node)
                    new.ops[i] = table[type(op)]()
                    yield _Site(operator, node, _expr(new), node.lineno)
    elif isinstance(node, ast.BinOp) and type(node.op) in _ARITH:
        new_bin = copy.deepcopy(node)
        new_bin.op = _ARITH[type(node.op)]()
        yield _Site("arithmetic", node, _expr(new_bin), node.lineno)
    elif isinstance(node, ast.AugAssign) and type(node.op) in _ARITH:
        new_aug = copy.deepcopy(node)
        new_aug.op = _ARITH[type(node.op)]()
        yield _Site("arithmetic", node, ast.unparse(new_aug), node.lineno)
    elif isinstance(node, ast.BoolOp):
        new_bool = copy.deepcopy(node)
        new_bool.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        yield _Site("boolean", node, _expr(new_bool), node.lineno)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        yield _Site("drop-not", node, _expr(node.operand), node.lineno)
    elif isinstance(node, ast.If | ast.While | ast.IfExp) and not _guard(node.test):
        test = node.test
        yield _Site("negate-condition", test, f"(not {_expr(test)})", test.lineno)
    elif isinstance(node, ast.Return) and node.value is not None:
        value = node.value
        if not (isinstance(value, ast.Constant) and value.value is None):
            yield _return_none(node, value)
    elif isinstance(node, ast.Constant):
        const = node.value
        if type(const) is bool:  # not via a dict: True == 1 as a key
            yield _Site("constant", node, "(False)" if const else "(True)", node.lineno)
        elif type(const) is int and const in (0, 1):
            yield _Site("constant", node, "(1)" if const == 0 else "(0)", node.lineno)


def _walk(node: ast.AST) -> Iterator[ast.AST]:
    """Nodes in source order, skipping what mutation leaves alone."""
    if isinstance(node, ast.stmt) and _arid(node):
        return
    if isinstance(node, ast.JoinedStr | ast.TypeAlias):
        return  # f-strings and type aliases: no behaviour worth mutating
    yield node
    for name, value in ast.iter_fields(node):
        if name in ("annotation", "returns", "type_params", "decorator_list"):
            continue  # types and decorators aren't the PR's logic
        if isinstance(node, ast.If | ast.While) and name == "test" and _guard(node.test):
            continue
        children = value if isinstance(value, list) else [value]
        for child in children:
            if isinstance(child, ast.AST):
                yield from _walk(child)


def _offsets(source: bytes) -> list[int]:
    """Byte offset where each line starts (ast lines are 1-based)."""
    starts, total = [], 0
    for line in source.splitlines(keepends=True):
        starts.append(total)
        total += len(line)
    starts.append(total)
    return starts


def _split_bom(source: str) -> tuple[str, str]:
    """(the UTF-8 byte-order mark the source starts with, or "", and the rest).

    Python reads a leading BOM as an encoding mark, but ``ast.parse`` and ``compile`` on
    text reject it. Mutant lines and columns are counted in the rest, as Python counts them.
    """
    body = source.removeprefix("\ufeff")
    return source[: len(source) - len(body)], body


def _span(starts: list[int], node: ast.AST) -> tuple[int, int, int, int]:
    line, col = getattr(node, "lineno", 0), getattr(node, "col_offset", 0)
    end_line, end_col = getattr(node, "end_lineno", line), getattr(node, "end_col_offset", col)
    return line, col, end_line or line, end_col or col


def apply(source: str, mutant: Mutant) -> str:
    """The source with one mutant applied (a leading byte-order mark is kept)."""
    bom, body = _split_bom(source)
    data = body.encode("utf-8")
    starts = _offsets(data)
    start = starts[mutant.line - 1] + mutant.col
    end = starts[mutant.end_line - 1] + mutant.end_col
    return bom + (data[:start] + mutant.replacement.encode("utf-8") + data[end:]).decode("utf-8")


def mutants_for(path: str, source: str, lines: set[int], per_line: int = 1) -> list[Mutant]:
    """Mutants for the given (changed) lines of one Python file, in a fixed order.

    Each line keeps at most ``per_line`` mutants, by operator priority then column. A mutant
    whose result doesn't compile is dropped.
    """
    _, body = _split_bom(source)
    try:
        tree = ast.parse(body, filename=path)
    except (SyntaxError, ValueError):
        return []
    data = body.encode("utf-8")
    starts = _offsets(data)
    by_line: dict[int, list[Mutant]] = {}
    for node in _walk(tree):
        for site in _sites_of(node):
            if site.line not in lines:
                continue
            line, col, end_line, end_col = _span(starts, site.node)
            original = data[starts[line - 1] + col : starts[end_line - 1] + end_col].decode(
                "utf-8", errors="replace"
            )
            short = " ".join(original.split())
            mutant = Mutant(
                path=path, line=line, col=col, end_line=end_line, end_col=end_col,
                operator=site.operator, replacement=site.replacement,
                original=short if len(short) <= 80 else short[:77] + "...",
            )  # fmt: skip
            by_line.setdefault(site.line, []).append(mutant)
    kept: list[Mutant] = []
    for line in sorted(by_line):
        ranked = sorted(by_line[line], key=lambda m: (_PRIORITY[m.operator], m.col, m.end_col))
        taken = 0  # counted per line the mutants belong to, whatever lines they span
        for mutant in ranked:
            if taken >= per_line:
                break
            mutated = apply(source, mutant)
            if mutated == source or not _compiles(mutated, path):
                continue
            kept.append(mutant)
            taken += 1
    return sorted(kept, key=lambda m: (m.line, m.col, _PRIORITY[m.operator]))


def _compiles(source: str, path: str) -> bool:
    try:
        compile(_split_bom(source)[1], path, "exec", dont_inherit=True)
    except (SyntaxError, ValueError):
        return False
    return True


# ── what to mutate ─────────────────────────────────────────────────────────────────


def targets(ctx: Context) -> tuple[dict[str, set[int]], list[str]]:
    """(changed Python source files -> their added or modified lines, other changed code).

    Test files and test-runner config are never mutated: they are the oracle. The selection
    lives in covmap (which this module already imports) so the two don't import each other.
    """
    return covmap.targets(ctx)


def plan(head_tree: Path, changed: dict[str, set[int]], per_line: int) -> list[Mutant]:
    """Every mutant for the changed lines, in a fixed order (path, line, column)."""
    mutants: list[Mutant] = []
    for path in sorted(changed):
        file = head_tree / path
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="replace")
        mutants += mutants_for(path, text, changed[path], per_line)
    return mutants


# ── running ─────────────────────────────────────────────────────────────────────────


class _Runner:
    """One prepared tree, its test command and the sandbox it runs in."""

    def __init__(self, tree: Path, work: Path, sandbox: testrun.Sandbox, tool: str,
                 command: str) -> None:  # fmt: skip
        self.tree, self.work, self.sandbox = tree, work, sandbox
        self.tool, self.command = tool, command
        self.home = work / "home"
        self.runs = 0
        self.report = work

    def test(
        self, timeout: int | None = None, env: dict[str, str] | None = None
    ) -> tuple[testrun.Run, bool]:
        """Run the tests once; returns the run and whether it timed out.

        ``env`` adds variables (the coverage plugin's), with ``{report}`` replaced by this
        run's report directory, which is kept in ``self.report``.
        """
        self.runs += 1
        report = self.work / f"report-{self.runs:04d}"
        report.mkdir()
        self.sandbox.own(report)
        self.report = report
        run = testrun.Run(language="python", tree="head", tool=self.tool, commands=[],
                          isolation=self.sandbox.isolation, ran=False)  # fmt: skip
        extra = {"PYTHONDONTWRITEBYTECODE": "1"}
        extra.update({k: v.replace("{report}", str(report)) for k, v in (env or {}).items()})
        run.exit_code = self.sandbox.run(
            self.command.replace("{report}", str(report)), self.tree, self.home,
            extra_env=extra, timeout=timeout,
        )  # fmt: skip
        self.sandbox.reclaim(report)
        testrun.read_report(run, self.tool, report)
        return run, run.exit_code == 124 and not run.ran

    def write(self, rel: str, data: bytes) -> None:
        """Replace one file in the tree (taking it back from the sandbox user first)."""
        target = self.tree / rel
        self.sandbox.reclaim(target)
        target.write_bytes(data)
        self.sandbox.own(target)
        cache = target.parent / "__pycache__"
        for stale in sorted(cache.glob(f"{target.stem}.*.pyc")) if cache.is_dir() else []:
            try:
                stale.unlink()
            except OSError:
                pass


def _passed(run: testrun.Run) -> set[str]:
    failed = {r.name for r in run.results if r.outcome == "failed"}
    return {r.name for r in run.results if r.outcome == "passed"} - failed


def _judge(mutant: Mutant, run: testrun.Run, timed_out: bool, oracle: set[str]) -> None:
    """Killed when an oracle test fails or doesn't report; timed out counts as caught."""
    if timed_out:
        mutant.outcome = "timeout"
        return
    failed = {r.name for r in run.results if r.outcome == "failed"}
    reported = {r.name for r in run.results}
    mutant.killed_by = sorted(oracle & failed)
    missing = oracle - reported
    mutant.outcome = "killed" if (mutant.killed_by or missing or not run.ran) else "survived"


def _finish(evidence: MutationEvidence, started: float) -> MutationEvidence:
    counts = {o: sum(1 for m in evidence.mutants if m.outcome == o) for o in
              ("killed", "timeout", "survived")}  # fmt: skip
    evidence.killed, evidence.timeouts = counts["killed"], counts["timeout"]
    evidence.survived = counts["survived"]
    evidence.lines = len({(m.path, m.line) for m in evidence.mutants})
    evidence.files = sorted({m.path for m in evidence.mutants})
    caught = evidence.killed + evidence.timeouts
    if evidence.status == "measured" and caught + evidence.survived:
        evidence.score = round(caught / (caught + evidence.survived), 4)
    evidence.seconds = round(time.monotonic() - started, 1)
    return evidence.seal()


def run(
    base_tree: Path,
    head_tree: Path,
    standards: Standards,
    changed: dict[str, set[int]],
    shas: tuple[str, str, str],
    sandbox_user: str | None = None,
    timeout: int = 1800,
    budget: Budget | None = None,
    not_measured: list[str] | None = None,
    mutant_timeout: int | None = None,
    selection: Selection = "coverage",
    coverage_map: covmap.CoverageMap | None = None,
    network: NetworkPolicy | None = None,
) -> MutationEvidence:
    """Mutate the changed lines and run the trusted tests once per mutant.

    ``changed`` maps changed Python source files to their added or modified lines.
    ``timeout`` bounds setup and the unmutated run; each mutant gets ``mutant_timeout``
    seconds (default: four times the unmutated run, at least 30).

    With ``selection="coverage"`` each mutant runs only the tests that execute its line,
    from ``coverage_map`` or, without one, from a map collected during the unmutated run.
    When no usable map is available, the whole suite runs; the verdicts are the same.

    ``network`` runs setup and every mutant in the hardened sandbox ``forge tests run``
    uses (no network for the tests); None keeps the old behaviour.
    """
    budget = budget or Budget()
    started = time.monotonic()
    base_sha, head_sha, policy_sha = shas
    sandbox = testrun.Sandbox(sandbox_user, timeout, network)
    evidence = MutationEvidence(base=base_sha, head=head_sha, policy_revision=policy_sha,
                                budget=budget, status="n/a", isolation=sandbox.isolation,
                                not_measured=list(not_measured or []))  # fmt: skip
    evidence.sandbox = sandbox.record()
    evidence.mutants = plan(head_tree, changed, budget.per_line)
    if not evidence.mutants:
        evidence.status = "none"
        evidence.reason = "no changed Python lines to mutate"
        return _finish(evidence, started)
    if len(evidence.mutants) > budget.max_mutants:
        evidence.reason = (f"over budget: {len(evidence.mutants)} mutants, "
                           f"max_mutants is {budget.max_mutants}")  # fmt: skip
        return _finish(evidence, started)
    with tempfile.TemporaryDirectory(prefix="forge-mutation-") as tmp:
        work = Path(tmp)
        if sandbox_user:
            work.chmod(0o755)
        try:
            _run_all(evidence, base_tree, head_tree, standards, sandbox, work, budget,
                     started, mutant_timeout, selection, coverage_map)  # fmt: skip
        finally:
            if sandbox_user:  # give the scratch space back so it can be removed
                sandbox.reclaim(work)
    return _finish(evidence, started)


# ── test selection from a coverage map ──────────────────────────────────────────────


def function_body_lines(source: str) -> set[int]:
    """Lines inside function bodies: they only run when the function is called.

    Everything else (module and class bodies, ``def`` lines, decorators, default values)
    runs on import, so a mutant there can affect any test.
    """
    try:
        tree = ast.parse(_split_bom(source)[1])
    except (SyntaxError, ValueError):
        return set()
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            lines.update(range(node.body[0].lineno, (node.end_lineno or 0) + 1))
    return lines


class _Selector:
    """Which tests a mutant needs, from a coverage map; None means the whole suite."""

    def __init__(self, cmap: covmap.CoverageMap, tree: Path, mutants: list[Mutant]) -> None:
        self.cmap = cmap
        self.names = {t.node_id: t.name for t in cmap.tests}
        self.spawned = {t.node_id for t in cmap.tests if t.spawned}
        self.bodies = {
            path: function_body_lines((tree / path).read_text(encoding="utf-8", errors="replace"))
            for path in sorted({m.path for m in mutants})
        }

    def tests_for(self, mutant: Mutant) -> list[str] | None:
        span = range(mutant.line, mutant.end_line + 1)
        if not set(span) <= self.bodies.get(mutant.path, set()):
            return None  # runs on import: any test may depend on it
        if self.cmap.runs_outside_tests(mutant.path, span):
            return None  # ran in a wide fixture or on import
        # Tests that start another process always run: their child's lines aren't traced.
        return sorted(set(self.cmap.covering(mutant.path, span)) | self.spawned)


def _usable(cmap: covmap.CoverageMap | None, head: str, oracle: set[str]) -> str | None:
    """Why a map can't select tests, or None when it can."""
    if cmap is None:
        return "no coverage map"
    if cmap.head != head:
        return f"the coverage map is for commit {cmap.head[:12]}, not this head"
    if cmap.status != "measured":
        return f"coverage map {cmap.status}: {cmap.reason}"
    if cmap.spawned_outside_tests:
        return "a process was started outside any test, so its lines can't be mapped"
    missing = oracle - {t.name for t in cmap.tests}
    if missing:
        return f"{len(missing)} passing test(s) missing from the coverage map"
    return None


def _clean_run(
    runner: _Runner,
    evidence: MutationEvidence,
    standards: Standards,
    selection: Selection,
    given: covmap.CoverageMap | None,
) -> tuple[testrun.Run, covmap.CoverageMap | None]:
    """The unmutated run, collecting a coverage map in it when one is wanted."""
    if selection == "full" or given is not None:
        clean, _ = runner.test()
        return clean, given
    plugin = covmap.install_plugin(runner.work)
    out = Path("{report}") / "coverage.jsonl"
    clean, _ = runner.test(env=covmap.plugin_env(plugin, out, root=runner.tree))
    cmap = covmap.CoverageMap(base=evidence.base, head=evidence.head,
                              policy_revision=evidence.policy_revision, status="n/a",
                              isolation=evidence.isolation, tool=runner.tool,
                              commands=evidence.commands,
                              sandbox=evidence.sandbox)  # fmt: skip
    _, session = covmap.read_records(runner.report / out.name)
    covmap.fill(cmap, runner.report / out.name, clean, runner.tree, standards,
                runner.sandbox.timeout)  # fmt: skip
    if not clean.ran and session is None and clean.exit_code != 124:
        clean, _ = runner.test()  # the plugin may be what broke the run: once without it
    return clean, cmap.seal()


def _run_all(
    evidence: MutationEvidence,
    base_tree: Path,
    head_tree: Path,
    standards: Standards,
    sandbox: testrun.Sandbox,
    work: Path,
    budget: Budget,
    started: float,
    mutant_timeout: int | None,
    selection: Selection = "full",
    given: covmap.CoverageMap | None = None,
) -> None:
    tree = work / "tree"
    testrun.prepare(base_tree, head_tree, tree, standards)
    tool = testrun.detect_tool(tree, "python", standards)
    evidence.tool = tool
    sandbox.begin(tool)
    evidence.sandbox = sandbox.record()
    if sandbox.refused:
        evidence.reason = sandbox.refused
        return
    if tool is None or tool not in testrun.DEFAULTS:
        evidence.reason = "no Python test runner configured"
        return
    setup, command = testrun.DEFAULTS[tool]
    setup = standards.tests.setup if standards.tests.setup is not None else setup
    command = standards.tests.run or command
    evidence.commands = [*setup, command]
    runner = _Runner(tree, work, sandbox, tool, command)
    runner.home.mkdir()
    for path in (tree, runner.home):
        sandbox.own(path)
    for step in setup:
        code = sandbox.run(step, tree, runner.home, phase="setup")
        if code != 0:
            evidence.reason = f"setup failed ({code}): {step}"
            evidence.sandbox = sandbox.record()
            return
    evidence.sandbox = sandbox.record()
    if tool != "pytest" and selection == "coverage":
        selection = "full"
        evidence.selection_reason = f"test selection needs pytest; the test runner is {tool}"
    clean_started = time.monotonic()
    clean, cmap = _clean_run(runner, evidence, standards, selection, given)
    oracle = _passed(clean)
    if not clean.ran or not oracle:
        evidence.reason = "no test passed on the unmutated head, so nothing can catch a mutant"
        return
    evidence.oracle_tests = sorted(oracle)
    per_mutant = mutant_timeout or max(30, int((time.monotonic() - clean_started) * 4) + 10)
    evidence.mutant_timeout = per_mutant
    selector: _Selector | None = None
    if selection == "coverage":
        why = _usable(cmap, evidence.head, oracle)
        if why is None and cmap is not None:
            selector = _Selector(cmap, tree, evidence.mutants)
            evidence.test_selection, evidence.coverage_map = "coverage", cmap.fingerprint
        evidence.selection_reason = why
    plugin = covmap.install_plugin(work) if selector is not None else None
    originals = {m.path: (tree / m.path).read_bytes() for m in evidence.mutants}
    for index, mutant in enumerate(evidence.mutants):
        if time.monotonic() - started > budget.max_seconds:
            evidence.reason = (f"stopped at the {budget.max_seconds}s safety cap after "
                               f"{index} of {len(evidence.mutants)} mutants")  # fmt: skip
            return
        chosen = selector.tests_for(mutant) if selector is not None else None
        judged = oracle
        env: dict[str, str] | None = None
        if chosen is not None and selector is not None and plugin is not None:
            judged = oracle & {selector.names[n] for n in chosen}
            mutant.tests_run = len(chosen) if judged else 0
            if not judged:  # no passing test executes this line: nothing can catch it
                mutant.outcome = "survived"
                continue
            picks = covmap.write_selection(work / f"select-{index:04d}.json", chosen)
            env = covmap.plugin_env(plugin, Path("{report}") / "selection.jsonl", select=picks)
        source = originals[mutant.path].decode("utf-8", errors="replace")
        runner.write(mutant.path, apply(source, mutant).encode("utf-8"))
        try:
            result, timed_out = runner.test(per_mutant, env=env)
        finally:
            runner.write(mutant.path, originals[mutant.path])
        if env is not None and not _selection_applied(runner.report):
            judged, mutant.tests_run = oracle, None  # the plugin didn't load: a full run
        _judge(mutant, result, timed_out, judged)
    evidence.status = "measured"
    added = set(testrun.trusted_tests(head_tree, standards))
    added -= set(testrun.trusted_tests(base_tree, standards))
    evidence.new_tests = sorted(added & oracle)
    killers = {t for m in evidence.mutants for t in m.killed_by}
    evidence.new_tests_killing_nothing = sorted(set(evidence.new_tests) - killers)


def _selection_applied(report: Path) -> bool:
    _, session = covmap.read_records(report / "selection.jsonl")
    return session is not None and session.get("selected") is not None


def collect(
    ctx: Context,
    sandbox_user: str | None = None,
    timeout: int = 1800,
    budget: Budget | None = None,
    mutant_timeout: int | None = None,
    selection: Selection = "coverage",
    coverage_map: covmap.CoverageMap | None = None,
    network: NetworkPolicy | None = None,
) -> MutationEvidence:
    """Mutation evidence for the PR a scoring context describes."""
    changed, other = targets(ctx)
    return run(
        ctx.base_tree, ctx.head_tree, ctx.standards["python"], changed,
        (ctx.compare_sha, ctx.head_sha, ctx.policy_sha), sandbox_user=sandbox_user,
        timeout=timeout, budget=budget, not_measured=other, mutant_timeout=mutant_timeout,
        selection=selection, coverage_map=coverage_map, network=network,
    )  # fmt: skip


def load(path: Path) -> MutationEvidence:
    """Read mutation evidence from a file, refusing it if its fingerprint doesn't match."""
    evidence = MutationEvidence.model_validate_json(path.read_text(encoding="utf-8"))
    if evidence.seal().fingerprint != evidence.fingerprint:
        raise ValueError(f"{path}: mutation evidence fingerprint doesn't match its contents")
    return evidence


# ── reporting ───────────────────────────────────────────────────────────────────────


def summary(evidence: MutationEvidence) -> str:
    """One line: the changed-line mutation score, or why there isn't one."""
    if evidence.status == "none":
        return f"not measured: {evidence.reason}"
    if evidence.status == "n/a" or evidence.score is None:
        return f"n/a: {evidence.reason}"
    caught = evidence.killed + evidence.timeouts
    total = caught + evidence.survived
    timed = f"; {evidence.timeouts} timed out" if evidence.timeouts else ""
    return (f"{evidence.score:.0%} of mutants caught ({caught} of {total}{timed}) on "
            f"{evidence.lines} changed line(s) in {len(evidence.files)} file(s)")  # fmt: skip


def markdown(evidence: MutationEvidence, head: str | None = None, limit: int = 20) -> str:
    """The scorecard section: shown for a person to read, never scored or gated."""
    lines = ["", "### Mutation testing on changed lines (informational)", "",
             "Shown, never scored: it doesn't change any score, the gate or the fingerprint.",
             ""]  # fmt: skip
    if head is not None and evidence.head != head:
        lines += [f"Evidence is for commit `{evidence.head[:12]}`, not this head; not shown.", ""]
        return "\n".join(lines)
    lines.append(f"**{summary(evidence)}**")
    if evidence.isolation == "none" and evidence.status == "measured":
        lines.append("_Ran without the sandbox user: treat as a local preview._")
    if evidence.test_selection == "coverage" and evidence.status == "measured":
        lines.append("_Each mutant ran only the tests that execute its line "
                     "(per-test coverage map)._")  # fmt: skip
    survivors = evidence.surviving()
    if survivors:
        lines += ["", "<details><summary>Mutants no test caught: "
                  f"{len(survivors)}</summary>", "", "| Where | Change |", "|---|---|"]  # fmt: skip
        for m in survivors[:limit]:
            change = f"{mdtable.code(m.original)} → {mdtable.code(m.replacement)}"
            unrun = "; no test executes this line" if m.tests_run == 0 else ""
            where = mdtable.code(f"{m.path}:{m.line}")
            lines.append(f"| {where} | {change} ({mdtable.cell(m.operator)}{unrun}) |")
        if len(survivors) > limit:
            lines.append(f"| | …and {len(survivors) - limit} more |")
        lines += ["", "</details>"]
    if evidence.new_tests_killing_nothing:
        names = ", ".join(f"`{t}`" for t in evidence.new_tests_killing_nothing)
        lines += ["", f"New tests that caught no mutant: {names}. A test that catches nothing "
                  "on the changed lines isn't evidence for them."]  # fmt: skip
    if evidence.not_measured:
        lines += ["", f"Not measured (Python only for now): {len(evidence.not_measured)} "
                  "changed file(s) in other languages."]  # fmt: skip
    lines.append("")
    return "\n".join(lines)
