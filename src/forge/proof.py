"""The proof report: how Forge's current scores did on the pooled replay, published as is.

``build`` pools ``backtest.jsonl`` files from ``forge replay`` (any number of repos and
shards), and reports, for the scores Forge gives **today** (not a fit):

- the headline backtest (catch rate, review load, precision, lift over "flag the largest
  PRs" and over churn), weighted to stand for the full history;
- per repo, the same few numbers, so no single repo hides behind the pool;
- per dimension, its AUC against PR size's AUC with a paired-bootstrap 95% interval, and a
  verdict: **gating** only if it beats size by at least ``MIN_LIFT`` with the interval above
  zero, otherwise **informational**;
- the calibration proposal (``forge calibrate``) on the same rows.

Unflattering results are reported the same way as flattering ones; nothing is filtered.
"""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from forge import backtest, calibrate, rowfile
from forge.backtest import Row

MIN_LIFT = 0.05
MIN_POSITIVES = 30  # below this the interval is too wide to trust either way


class DimensionVerdict(BaseModel):
    id: str
    prs: int
    auc: float | None
    size_auc: float | None
    lift: float | None
    lift_ci: tuple[float, float] | None
    positives: int = 0
    verdict: Literal["gating", "informational"]
    reason: str = ""


class RepoLine(BaseModel):
    repo: str
    prs: int
    population: float
    positives: int
    catch_rate: float | None
    review_load: float
    risk_auc: float | None
    size_auc: float | None


class Proof(BaseModel):
    rows: int
    population: float
    repos: list[RepoLine]
    headline: backtest.Metrics
    any_label: backtest.Metrics
    dimensions: list[DimensionVerdict]
    # the same check against R1 (sent back in review); empty when no row has review history
    review_dimensions: list[DimensionVerdict] = []
    calibration: calibrate.Calibration


def _stderr(note: str) -> None:
    print(f"forge: {note}", file=sys.stderr)


def load(paths: list[Path], warn: Callable[[str], None] = _stderr) -> list[Row]:
    """Rows from every file, one per (repo, PR): shards and reruns never double-count.

    A partly written last line (a replay killed mid-write, e.g. a shard that timed out) is
    skipped and reported through ``warn``; its PR counts as not scored."""
    seen: dict[tuple[str, str], Row] = {}
    for path in paths:
        found = rowfile.read(path)
        if found.partial_tail:
            warn(f"{path}: skipped a partly written last line (an interrupted replay)")
        for row in found.rows:
            seen.setdefault((row.repo, row.sha), row)
    return sorted(seen.values(), key=lambda r: (r.repo, r.merged_at, r.sha))


def _headline(r: Row) -> bool:
    return r.positive


def _review(r: Row) -> bool:
    return r.positive_review


def _dimension(dim: str, rows: list[Row], label: Callable[[Row], bool] = _headline
               ) -> DimensionVerdict:  # fmt: skip
    scored = [r for r in rows if dim in r.risk_by_dimension]
    y = [label(r) for r in scored]
    w = [r.weight for r in scored]
    scores = [float(r.risk_by_dimension[dim]) for r in scored]
    size = [math.log1p(r.lines_changed) for r in scored]
    a, s = backtest.auc(scores, y, w), backtest.auc(size, y, w)
    lift = round(a - s, 4) if a is not None and s is not None else None
    ci = calibrate._bootstrap_lift(scores, size, y, w) if lift is not None else None
    positives = sum(y)
    if positives < MIN_POSITIVES:
        reason = f"only {positives} positives (needs {MIN_POSITIVES}): not proven"
    elif lift is None or lift < MIN_LIFT:
        reason = "doesn't beat PR size by enough"
    elif ci is None or ci[0] <= 0:
        reason = "the lift's interval includes zero"
    else:
        reason = "beats PR size"
    verdict: Literal["gating", "informational"] = (
        "gating" if reason == "beats PR size" else "informational"
    )
    return DimensionVerdict(id=dim, prs=len(scored), auc=a, size_auc=s, lift=lift, lift_ci=ci,
                            positives=positives, reason=reason, verdict=verdict)  # fmt: skip


def _repo(name: str, rows: list[Row]) -> RepoLine:
    m = backtest.metrics(rows)
    return RepoLine(repo=name, prs=m.prs, population=m.population, positives=m.positives,
                    catch_rate=m.catch_rate, review_load=m.review_load,
                    risk_auc=m.auc.get("risk"),
                    size_auc=m.auc.get("size (lines changed)"))  # fmt: skip


def build(rows: list[Row], review_budget: float = 0.2) -> Proof:
    repos = sorted({r.repo for r in rows})
    dims = sorted({d for r in rows for d in r.risk_by_dimension})
    return Proof(
        rows=len(rows), population=round(sum(r.weight for r in rows), 1),
        repos=[_repo(name, [r for r in rows if r.repo == name]) for name in repos],
        headline=backtest.metrics(rows), any_label=backtest.metrics(rows, any_label=True),
        dimensions=[_dimension(d, rows) for d in dims],
        review_dimensions=[_dimension(d, rows, _review) for d in dims]
        if any(r.positive_review for r in rows) else [],
        calibration=calibrate.run(rows, review_budget),
    )  # fmt: skip


def _f(v: Any) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, tuple):
        return f"[{v[0]:+.3f}, {v[1]:+.3f}]"
    return f"{v:.3f}" if isinstance(v, float) else str(v)


def markdown(p: Proof, title: str = "Forge proof report") -> str:
    pct = backtest._pct
    lines = [
        f"# {title}", "",
        f"{p.rows} merged PRs from {len(p.repos)} repositories, scored exactly as the gate "
        f"would have scored them, weighted to stand for {p.population:g} merged PRs. "
        "Positives are PRs later reverted or named as a regression's cause (L1 + L2). "
        "Forge's scores are today's, not fitted to these PRs.", "",
        "## Does each dimension beat \"flag the largest PRs\"?", "",
        f"A dimension gates only if it is measured on at least {MIN_POSITIVES} positives, its "
        f"AUC beats PR size's by at least {MIN_LIFT}, and the 95% interval of that lift is "
        "above zero; otherwise it is informational.", "",
        *_table(p.dimensions, "Verdict | Why", lambda d: f"{d.verdict} | {d.reason}"), "",
        "## Per repository", "",
        "| Repository | PRs replayed | Stand for | Positives | Catch rate | Review load "
        "| Risk AUC | Size AUC |", "|---|---|---|---|---|---|---|---|",
        *[f"| {r.repo} | {r.prs} | {r.population:g} | {r.positives} | {pct(r.catch_rate)} | "
          f"{pct(r.review_load)} | {_f(r.risk_auc)} | {_f(r.size_auc)} |" for r in p.repos], "",
        *_review_section(p),
        *backtest._section(p.headline, "Pooled: reverted or regression-linked (L1 + L2)"),
        *backtest._section(p.any_label, "Pooled, robustness: any label"),
        calibrate.markdown(p.calibration),
    ]  # fmt: skip
    return "\n".join(lines)


def _table(dims: list[DimensionVerdict], last: str,
           cells: Callable[[DimensionVerdict], str]) -> list[str]:  # fmt: skip
    """Each dimension's AUC against PR size, with ``last`` columns filled by ``cells``."""
    head = f"| Dimension | PRs | Positives | AUC | Size AUC | Lift | 95% interval | {last} |"
    return [head, "|---" * head.count(" | ") + "|---|",
            *[f"| {d.id} | {d.prs} | {d.positives} | {_f(d.auc)} | {_f(d.size_auc)} | "
              f"{_f(d.lift)} | {_f(d.lift_ci)} | {cells(d)} |" for d in dims]]  # fmt: skip


def _review_section(p: Proof) -> list[str]:
    """The same check against R1 (sent back in review), never a verdict that gates."""
    if not p.review_dimensions:
        return []
    return [
        "## Against review: sent back by a reviewer (R1)", "",
        "PRs where a reviewer requested changes or reviewed again after a push. Far more common "
        "than reverts, but a different question: whether review found something, not whether "
        "the PR later broke. Shown for comparison; it never changes a verdict above.", "",
        *_table(p.review_dimensions, "Would be", lambda d: f"{d.verdict} ({d.reason})"), "",
    ]  # fmt: skip


def write(p: Proof, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    (out / "proof.json").write_text(p.model_dump_json(indent=1) + "\n", encoding="utf-8")
    verdicts = {d.id: d.verdict for d in p.dimensions}
    (out / "dimension-verdicts.json").write_text(json.dumps(verdicts, indent=1, sort_keys=True)
                                                 + "\n", encoding="utf-8")  # fmt: skip
    path = out / "proof.md"
    path.write_text(markdown(p), encoding="utf-8")
    return path


class CoverageInputError(ValueError):
    """A replay shard ``coverage`` can't read; the message names the file (and line)."""


_JSON_TYPES = {dict: "an object", list: "an array", str: "a string", bool: "a boolean",
               int: "a number", float: "a number", type(None): "null"}  # fmt: skip


def _json_type(value: object) -> str:
    return _JSON_TYPES.get(type(value), type(value).__name__)


def _plan(path: Path) -> tuple[str, int]:
    """The repository and the number of planned PRs in a shard's ``plan.json``."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CoverageInputError(f"{path}: cannot read the plan: {exc.strerror or exc}") from exc
    except UnicodeDecodeError as exc:
        raise CoverageInputError(f"{path}: not UTF-8 text") from exc
    try:
        plan = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CoverageInputError(f"{path}:{exc.lineno}: not valid JSON: {exc.msg}") from exc
    if not isinstance(plan, dict):
        raise CoverageInputError(f"{path}: expected a JSON object, got {_json_type(plan)}")
    for field, kind, expected in (("repo", "a string", str), ("picks", "an array", list)):
        if field not in plan:
            raise CoverageInputError(f'{path}: missing field "{field}"')
        if not isinstance(plan[field], expected):
            got = _json_type(plan[field])
            raise CoverageInputError(f'{path}: field "{field}" must be {kind}, got {got}')
    return plan["repo"], len(plan["picks"])


def _first_bad_row(path: Path) -> str | None:
    """``<line>: <problem>`` for the first line of ``path`` that isn't a backtest row."""
    for number, raw in enumerate(path.read_bytes().split(b"\n"), start=1):
        if not raw.strip():
            continue
        try:
            Row.model_validate_json(raw.decode("utf-8"))
        except UnicodeDecodeError:
            problem = "not UTF-8 text"
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(part) for part in first.get("loc", ()))
            problem = f"not a backtest row: {where + ': ' if where else ''}{first['msg']}"
        else:
            continue
        return f"{number}: {problem}"
    return None


def _scored(path: Path) -> set[str]:
    """The PRs a shard's ``backtest.jsonl`` scored; none when the file is missing."""
    if not path.is_file():
        return set()
    try:
        return {r.sha for r in load([path])}
    except (OSError, ValueError) as exc:  # ValidationError, UnicodeDecodeError are ValueErrors
        try:
            bad = _first_bad_row(path)
        except OSError:
            bad = None
        if bad is not None:
            raise CoverageInputError(f"{path}:{bad}") from exc
        if isinstance(exc, OSError):
            raise CoverageInputError(
                f"{path}: cannot read the rows: {exc.strerror or exc}"
            ) from exc
        raise CoverageInputError(f"{path}: cannot read the rows: {exc}".splitlines()[0]) from exc


def coverage(root: Path) -> str:
    """Per repository: PRs in the replay plan and PRs actually scored, across its shard
    directories under ``root`` (each holds plan.json and backtest.jsonl). A shard that timed
    out or failed shows up as a gap, never silently.

    Raises ``CoverageInputError``, naming the file (and line or field), when ``root`` isn't a
    directory or a shard's plan or rows can't be read."""
    if not root.is_dir():
        raise CoverageInputError(f"{root}: not a directory of replay shards")
    planned: dict[str, int] = {}
    scored: dict[str, set[str]] = {}
    for plan_file in sorted(root.glob("*/plan.json")):
        repo, picks = _plan(plan_file)
        planned[repo] = picks
        scored.setdefault(repo, set()).update(_scored(plan_file.parent / "backtest.jsonl"))
    lines = ["## Coverage", "", "| Repository | Planned | Scored | Complete |", "|---|---|---|---|"]
    for repo in sorted(planned):
        n, k = planned[repo], len(scored.get(repo, set()))
        lines.append(f"| {repo} | {n} | {k} | {'yes' if k >= n else 'no'} |")
    return "\n".join(lines) + "\n"
