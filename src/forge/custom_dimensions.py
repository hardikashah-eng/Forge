"""Custom dimensions: one reviewed YAML file each, in ``.forge/dimensions/``.

They are read from the **trusted** policy tree (the target branch), never from the PR, and
scored with the same arithmetic as the built-ins. Each one is part of the fingerprint
through its result and the SHA-256 of its file. See docs/dimensions.md.

Collectors measure one thing each, deterministically, with no network and no code from
the PR. A signal whose collector isn't built yet is reported as not measured; it never
passes silently.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from forge import gitutil, globs, pyast
from forge.context import Context
from forge.dimensions import (
    DimensionResult,
    Item,
    Signal,
    apply_gates,
    combine,
    misdirected,
    round_half_up,
)
from forge.policy import GATE_KEYS, gate_problems

DIRECTORY = Path(".forge") / "dimensions"
DEFAULT_CRITICALITY = 0.2
BUGFIX = re.compile(r"\b(fix|fixes|fixed|bug|hotfix|regression|revert)\b", re.IGNORECASE)


class AppliesTo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paths: list[str] = Field(default_factory=lambda: ["**"])
    languages: list[str] = Field(default_factory=list)
    profile_min_criticality: float | None = None


class SignalSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    collector: str
    label: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    good: float = 0.0
    bad: float = 1.0
    weight: float = 1.0


class Scoring(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Literal["weighted", "penalty"] = "weighted"
    signals: list[SignalSpec]


class DimensionFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    title: str
    version: int = 1
    status: Literal["active", "proposed", "disabled"] = "proposed"
    owner: str | None = None
    reviewed: Any = None
    applies_to: AppliesTo = Field(default_factory=AppliesTo)
    direction: Literal["higher_is_better", "lower_is_better"] = "higher_is_better"
    scoring: Scoring
    gates: dict[str, Any] = Field(default_factory=dict)
    aggregate: str = "min"

    @model_validator(mode="after")
    def _gates_that_act(self) -> DimensionFile:
        """A gate this file sets but Forge would never read is refused (the file then
        fails closed, like one that doesn't parse), never silently ignored."""
        problems = gate_problems(self.gates)
        wrong = [k for k in misdirected(self.gates, self.direction) if k in GATE_KEYS]
        problems += [f"gate {k} doesn't apply: this dimension is {self.direction}" for k in wrong]
        if problems:
            raise ValueError("; ".join(problems))
        return self


class Loaded(BaseModel):
    spec: DimensionFile
    path: str
    sha256: str


class Measured(BaseModel):
    """What a collector measured: a value, findings (for penalty scoring), or neither."""

    value: float | None = None
    findings: list[Item] = Field(default_factory=list)
    note: str = ""
    # For penalty scoring: how many violations this is. None means ``value`` is the count,
    # as for lines, files or commits. A collector whose value is good when high (a share
    # traced, a required file present) counts its violations here instead.
    violations: int | None = None


def load(policy_tree: Path) -> tuple[list[Loaded], list[str]]:
    """Every dimension file in the trusted tree, plus problems with files that don't parse
    or give a collector ``params`` it can't use. Built-in ids can't be reused."""
    found: list[Loaded] = []
    problems: list[str] = []
    for path in sorted((policy_tree / DIRECTORY).glob("*.y*ml")):
        raw = path.read_bytes()
        rel = str(DIRECTORY / path.name)
        try:
            spec = DimensionFile.model_validate(yaml.safe_load(raw) or {})
        except ValidationError as exc:
            problems += [f"{rel}: {_field_error(e)}" for e in exc.errors()]
            continue
        except yaml.YAMLError as exc:
            problems.append(f"{rel}: {str(exc).splitlines()[0]}")
            continue
        if unusable := param_problems(spec):
            problems += [f"{rel}: {problem}" for problem in unusable]
            continue
        found.append(Loaded(spec=spec, path=rel, sha256=hashlib.sha256(raw).hexdigest()))
    return found, problems


def _field_error(error: Any) -> str:
    """One pydantic error as ``field: message``, so the problem says what to fix."""
    where = ".".join(map(str, error["loc"])) or "file"
    return f"{where}: {str(error['msg']).removeprefix('Value error, ')}"


# --- collectors ------------------------------------------------------------------------

Collector = Callable[[Context, list[str], dict[str, Any]], Measured]


def _profile(ctx: Context) -> dict[str, Any] | None:
    from forge import risk_profile

    return risk_profile.load(ctx.policy_tree)  # ProfileError: run_all refuses the dimension


def criticality(profile: dict[str, Any] | None, path: str) -> float:
    if profile is None:
        return DEFAULT_CRITICALITY
    best: tuple[int, float] | None = None
    for rule in profile.get("rules") or []:
        pattern = str(rule.get("path", ""))
        if globs.match(path, pattern) and (best is None or len(pattern) > best[0]):
            best = (len(pattern), float(rule.get("score", DEFAULT_CRITICALITY)))
    return best[1] if best else float(profile.get("default", DEFAULT_CRITICALITY))


def _diff_stats(ctx: Context, units: list[str], params: dict[str, Any]) -> Measured:
    metric = str(params.get("metric", "lines"))
    if metric == "files":
        return Measured(value=float(len(units)))
    lines = sum(len(ctx.line_changes(p)[0]) + len(ctx.line_changes(p)[1]) for p in units)
    return Measured(value=float(lines))


def _history(ctx: Context, units: list[str], params: dict[str, Any]) -> Measured:
    """Commits touching the units before the base: ``metric`` churn, bugfix or reverts."""
    metric = str(params.get("metric", "bugfix"))
    days = int(params.get("days", 365))
    when = int(ctx.git("show", "-s", "--format=%ct", ctx.compare_sha).strip() or 0)
    specs = [gitutil.literal_pathspec(unit) for unit in units]  # these files, not patterns
    subjects = ctx.git("log", "--format=%s", f"--since={when - days * 86_400}", ctx.compare_sha,
                       "--", *specs).splitlines() if units else []  # fmt: skip
    if metric == "reverts":
        return Measured(value=float(sum(s.lower().startswith("revert") for s in subjects)))
    if metric == "bugfix":
        return Measured(value=float(sum(bool(BUGFIX.search(s)) for s in subjects)))
    return Measured(value=float(len(subjects)))


def _profile_criticality(ctx: Context, units: list[str], params: dict[str, Any]) -> Measured:
    profile = _profile(ctx)
    note = "" if profile else "no reviewed risk profile; default criticality"
    return Measured(value=max((criticality(profile, p) for p in units), default=0.0), note=note)


def _requirement_ids(ctx: Context, units: list[str], params: dict[str, Any]) -> Measured:
    """Share of units traced to a requirement ID, in the PR's commit messages (all units)
    or in the unit's added lines (that unit)."""
    pattern = re.compile(str(params.get("pattern", r"REQ-[0-9]+")))
    sources = set(params.get("source") or ["commits", "code_comments"])
    note = "pr_description isn't available offline; not read" if "pr_description" in sources else ""
    if not units:
        return Measured(value=None, note=note)
    if "commits" in sources:
        log = ctx.git("log", "--format=%B", f"{ctx.compare_sha}..{ctx.head_sha}")
        if pattern.search(log):
            return Measured(value=1.0, note=note, violations=0)
    untraced: list[Item] = []
    for path in units:
        text = ctx.read("head", path) or ""
        lines = text.splitlines()
        added = ctx.line_changes(path)[0]
        cited = "code_comments" in sources and any(
            pattern.search(lines[n - 1]) for n in added if 0 < n <= len(lines)
        )
        if not cited:
            untraced.append(Item(signal="requirement_ids", path=path,
                                 message="not traced to a requirement"))  # fmt: skip
    traced = len(units) - len(untraced)
    return Measured(value=traced / len(units), findings=untraced, note=note,
                    violations=len(untraced))  # fmt: skip


def _file_present(ctx: Context, units: list[str], params: dict[str, Any]) -> Measured:
    """1 when the PR also changes a file matching ``require_changed`` (or none was needed)."""
    when = params.get("when_changed") or {}
    floor = when.get("profile_min_criticality")
    if floor is not None:
        profile = _profile(ctx)
        units = [p for p in units if criticality(profile, p) >= float(floor)]
    if not units:
        return Measured(value=1.0, note="not required by this change", violations=0)
    wanted = [str(p) for p in params.get("require_changed") or []]
    if any(globs.match_any(p, wanted) for p in ctx.changed):
        return Measured(value=1.0, violations=0)
    needed = ", ".join(wanted) or "a required file"
    missing = Item(signal="file_present", path=units[0], message=f"needs a change to {needed}")
    return Measured(value=0.0, findings=[missing], violations=1)


def _pattern(ctx: Context, units: list[str], params: dict[str, Any]) -> Measured:
    """Findings: added lines in the units that match ``pattern`` (``points`` each)."""
    pattern = re.compile(str(params["pattern"]))
    message = str(params.get("message", "matches a forbidden pattern"))
    findings: list[Item] = []
    for path in units:
        lines = (ctx.read("head", path) or "").splitlines()
        for n in sorted(ctx.line_changes(path)[0]):
            if 0 < n <= len(lines) and pattern.search(lines[n - 1]):
                findings.append(Item(signal="pattern", path=path, line=n, message=message))
    return Measured(value=float(len(findings)), findings=findings, violations=len(findings))


def _call_graph(ctx: Context, units: list[str], params: dict[str, Any]) -> Measured:
    """From the resolved Python call graph (forge.callgraph), over the units' touched
    functions: the most ``callers`` (other files using one directly), the widest ``reach``
    (other files reaching one through any chain), the most ``calls`` (fan-out), or the
    number of ``new_edges`` (module dependencies the change adds)."""
    from forge import callgraph

    metric = str(params.get("metric", "reach"))
    changes = callgraph.python_changes(ctx, units)
    skipped = len([p for p in units if p not in changes and ctx.language_of(p)])
    note = f"{skipped} non-Python code file(s) not graphed" if skipped else ""
    if not changes:
        return Measured(value=None if skipped else 0.0, note=note)
    try:
        head, base = callgraph._graphs(ctx)
    except callgraph.TooLarge as exc:
        return Measured(value=None, note=f"not measured: {exc}")
    if metric == "new_edges":
        mine = {pyast.module_name(p) for p in changes}
        edges = [e for e in callgraph.new_module_edges(head, base) if e.split(" -> ")[0] in mine]
        found = [Item(signal="call_graph", path=sorted(changes)[0], message=f"new dependency {e}")
                 for e in edges]  # fmt: skip
        return Measured(value=float(len(edges)), findings=found, note=note)
    touched = callgraph.touched(head, base, changes)
    value = max((float(getattr(t, metric)) for t in touched), default=0.0)
    return Measured(value=value, note=note)


COLLECTORS: dict[str, Collector] = {
    "call_graph": _call_graph,
    "diff_stats": _diff_stats,
    "file_present": _file_present,
    "history": _history,
    "pattern": _pattern,
    "profile_criticality": _profile_criticality,
    "requirement_ids": _requirement_ids,
}


# --- collector params ------------------------------------------------------------------

METRICS = {
    "call_graph": ("callers", "reach", "calls", "new_edges"),
    "diff_stats": ("lines", "files"),
    "history": ("churn", "bugfix", "reverts"),
}
SOURCES = ("commits", "code_comments", "pr_description")
ParamCheck = Callable[[dict[str, Any]], list[str]]


def _regex(key: str, required: bool = False) -> ParamCheck:
    def check(params: dict[str, Any]) -> list[str]:
        if key not in params:
            return [f"params.{key} is required"] if required else []
        if params[key] is None:
            return [f"params.{key} should be a regular expression, not null"]
        try:
            re.compile(str(params[key]))
        except re.error as exc:
            return [f"params.{key} isn't a regular expression: {exc}"]
        return []

    return check


def _one_of(key: str, allowed: tuple[str, ...]) -> ParamCheck:
    def check(params: dict[str, Any]) -> list[str]:
        if key not in params or params[key] in allowed:
            return []
        return [f"params.{key} should be one of {', '.join(allowed)}, not {params[key]!r}"]

    return check


def _number(key: str, convert: Callable[[Any], Any]) -> ParamCheck:
    """``key`` must convert the way its collector converts it (``int``, ``float``)."""

    def check(params: dict[str, Any]) -> list[str]:
        if key not in params:
            return []
        try:
            convert(params[key])
        except (TypeError, ValueError, OverflowError, ZeroDivisionError):
            return [f"params.{key} should be a number, not {params[key]!r}"]
        return []

    return check


def _names(key: str, allowed: tuple[str, ...] | None = None) -> ParamCheck:
    def check(params: dict[str, Any]) -> list[str]:
        value = params.get(key)
        if value is None:
            return []
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return [f"params.{key} should be a list, not {value!r}"]
        unknown = [v for v in value if allowed is not None and v not in allowed]
        return [f"params.{key} has {v!r}; known: {', '.join(allowed or ())}" for v in unknown]

    return check


def _when_changed(params: dict[str, Any]) -> list[str]:
    when = params.get("when_changed")
    if when is None:
        return []
    if not isinstance(when, dict):
        return [f"params.when_changed should be a mapping, not {when!r}"]
    floor = _number("profile_min_criticality", float)(when)
    return [problem.replace("params.", "params.when_changed.", 1) for problem in floor]


def _points(params: dict[str, Any]) -> list[str]:
    """Penalty scoring's ``points`` per finding: a number, never negative."""
    problems = _number("points", lambda v: Fraction(str(v)))(params)
    if not problems and Fraction(str(params.get("points", 10))) < 0:
        problems.append("params.points can't be negative")
    return problems


PARAM_CHECKS: dict[str, list[ParamCheck]] = {
    "call_graph": [_one_of("metric", METRICS["call_graph"])],
    "diff_stats": [_one_of("metric", METRICS["diff_stats"])],
    "file_present": [_when_changed, _names("require_changed")],
    "history": [_one_of("metric", METRICS["history"]), _number("days", int)],
    "pattern": [_regex("pattern", required=True)],
    "requirement_ids": [_regex("pattern"), _names("source", SOURCES)],
}


def param_problems(spec: DimensionFile) -> list[str]:
    """What each built collector can't use in its signal's ``params``: a value that would
    stop scoring (a bad regex, a word where a number belongs) or quietly measure something
    else (an unknown metric, a string where a list belongs). Unbuilt collectors are
    reported when scored."""
    problems: list[str] = []
    for s in spec.scoring.signals:
        checks = PARAM_CHECKS.get(s.collector, [])
        if spec.scoring.method == "penalty":
            checks = [*checks, _points]
        problems += [f"signal {s.id}: {p}" for check in checks for p in check(s.params)]
    return problems


# --- scoring ---------------------------------------------------------------------------


def _units(ctx: Context, applies: AppliesTo) -> list[str]:
    units = [p for p in sorted(ctx.changed) if globs.match_any(p, applies.paths)]
    if applies.languages:
        units = [p for p in units if ctx.language_of(p) in applies.languages]
    if applies.profile_min_criticality is not None:
        profile = _profile(ctx)
        units = [p for p in units if criticality(profile, p) >= applies.profile_min_criticality]
    return units


def _measure(ctx: Context, units: list[str], s: SignalSpec, result: DimensionResult) -> Measured:
    collector = COLLECTORS.get(s.collector)
    if collector is None:
        result.incomplete.append(f"{s.id}: collector {s.collector!r} isn't built yet")
        return Measured()
    measured = collector(ctx, units, s.params)
    if measured.note:
        result.incomplete.append(f"{s.id}: {measured.note}")
    return measured


def score(ctx: Context, loaded: Loaded) -> DimensionResult:
    spec = loaded.spec
    result = DimensionResult(id=spec.id, title=spec.title, direction=spec.direction, score=None,
                             spec_path=loaded.path, spec_version=spec.version,
                             spec_sha256=loaded.sha256)  # fmt: skip
    units = _units(ctx, spec.applies_to)
    result.extra["units"] = len(units)
    if not units:
        result.reasons.append("doesn't apply to this change")
        return result
    measured = [(s, _measure(ctx, units, s, result)) for s in spec.scoring.signals]
    if spec.scoring.method == "penalty":
        _penalty(measured, result)
    else:
        signals = [Signal(id=s.id, label=s.label or s.id, raw=m.value, good=s.good, bad=s.bad,
                          weight=s.weight) for s, m in measured]  # fmt: skip
        result.signals = signals
        result.score, _ = combine(signals, spec.direction)
    if result.score is None:
        result.gate = "review"
        result.reasons.append("too few signals could be measured to score it")
        return result
    overrides = ctx.policy.dimensions.get(spec.id)
    apply_gates(result, spec.gates, overrides.gates if overrides else {},
                ctx.policy.gate.on_check_error)  # fmt: skip
    return result


def _penalty(measured: list[tuple[SignalSpec, Measured]], result: DimensionResult) -> None:
    """100 minus points: each violation costs its signal's ``params.points`` (default 10).
    A violation is a finding, a missing required file or an untraced unit; for a count
    (lines, files, commits) each one is a violation. The signal shows what it cost."""
    lost = Fraction(0)
    for s, m in measured:
        if m.value is None:
            result.score = None
            return
        points = Fraction(str(s.params.get("points", 10)))
        count = Fraction(m.violations) if m.violations is not None else Fraction(str(m.value))
        lost += points * count
        result.items += m.findings
        cost = float(-points * count)
        result.signals.append(Signal(id=s.id, label=s.label or s.id, raw=m.value, good=0,
                                     bad=1, weight=0, points=cost))  # fmt: skip
    result.score = max(0, round_half_up(Fraction(100) - lost))


def run_all(ctx: Context, built_in: set[str] | None = None) -> list[DimensionResult]:
    """Score every active custom dimension. A file that doesn't parse, or reuses a built-in
    id, fails closed (the policy's ``on_check_error``), and so does a dimension that reads a
    risk profile that can't be used."""
    from forge import risk_profile

    loaded, problems = load(ctx.policy_tree)
    taken = built_in or set()
    problems += [f"{i.path}: id {i.spec.id!r} is a built-in dimension" for i in loaded
                 if i.spec.id in taken]  # fmt: skip
    loaded = [i for i in loaded if i.spec.id not in taken]
    results: list[DimensionResult] = []
    for item in loaded:
        enabled = ctx.policy.dimensions.get(item.spec.id)
        if item.spec.status != "active" or (enabled is not None and not enabled.enabled):
            continue
        try:
            results.append(score(ctx, item))
        except risk_profile.ProfileError as exc:
            refused = DimensionResult(id=item.spec.id, title=item.spec.title,
                                      direction=item.spec.direction, score=None,
                                      spec_path=item.path, spec_version=item.spec.version,
                                      spec_sha256=item.sha256)  # fmt: skip
            results.append(risk_profile.refuse(refused, ctx.policy.gate.on_check_error, exc))
    if problems:
        results.append(DimensionResult(id="custom_dimensions", title="Custom dimensions",
                                       direction="higher_is_better", score=None,
                                       gate=ctx.policy.gate.on_check_error,
                                       reasons=["a custom dimension file can't be read"],
                                       incomplete=problems))  # fmt: skip
    return results
