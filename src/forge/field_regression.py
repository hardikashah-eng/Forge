"""Convert normalized field escapes into reproducible tests and bench requirements."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat

from forge.hil import Id, Strict


class Sample(Strict):
    scenario: Id
    signals: dict[Id, FiniteFloat]


class Rule(Strict):
    signal: Id
    unit: Id
    op: Literal["max", "min", "p99"]
    bound: Literal["le", "ge"]
    limit: FiniteFloat
    minimum_samples: Annotated[int, Field(ge=1)]


class Replay(Strict):
    capabilities: list[Id]
    samples: list[Sample]


class Incident(Strict):
    incident: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
    scenario: Id
    field_ref: Id
    bench_ref: Id
    requirement: Id
    rule: Rule
    required_capabilities: list[Id]
    field: list[Sample]
    control: list[Sample]
    bench_result: Literal["passed", "not_run", "caught", "unknown"]
    bench_scenarios: list[Id] | None
    bench_signals: list[Id] | None
    bench_rules: list[Rule] | None
    bench_capabilities: list[Id] | None


def verdict(case: Incident, rows: list[Sample]) -> str:
    rule = case.rule
    matches = [s for s in rows if s.scenario == case.scenario]
    values = sorted(s.signals[rule.signal] for s in matches if rule.signal in s.signals)
    if len(values) != len(matches) or len(values) < rule.minimum_samples:
        return "inconclusive"
    value = {"max": values[-1], "min": values[0], "p99": values[(99 * len(values) - 1) // 100]}[
        rule.op
    ]
    ok = value <= rule.limit if rule.bound == "le" else value >= rule.limit
    return "pass" if ok else "fail"


def gaps(c: Incident) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if c.bench_scenarios is None or c.bench_signals is None:
        out["unknown_data"] = []
    if c.bench_scenarios is not None and c.scenario not in c.bench_scenarios:
        out.setdefault("data", []).append("scenario:" + c.scenario)
    if c.bench_signals is not None and c.rule.signal not in c.bench_signals:
        out.setdefault("data", []).append("signal:" + c.rule.signal)
    if c.bench_rules is None:
        out["unknown_metric"] = []
    elif c.rule not in c.bench_rules:
        out["metric"] = [c.requirement]
    if c.bench_capabilities is None:
        out["unknown_capability"] = []
    elif missing := sorted(set(c.required_capabilities) - set(c.bench_capabilities)):
        out["capability"] = missing
    return out


TEST = '''"""Generated regression controls. Run with pytest from this checkout."""
from pathlib import Path

from forge.field_regression import Incident, verdict

CASE = Incident.model_validate_json(Path(__file__).with_name("case.json").read_bytes())


def test_detect_field_escape() -> None:
    assert verdict(CASE, CASE.field) == "fail"


def test_preserve_healthy_control() -> None:
    assert verdict(CASE, CASE.control) == "pass"
'''

CHECK = '''"""Run the case against a new normalized replay supplied on stdin."""
import sys
from pathlib import Path

from forge.field_regression import Incident, check_replay

case = Incident.model_validate_json(Path(__file__).with_name("case.json").read_bytes())
raise SystemExit(check_replay(case, sys.stdin.buffer.read()))
'''


def check_replay(c: Incident, raw: bytes) -> int:
    replay = Replay.model_validate_json(raw)
    missing = sorted(set(c.required_capabilities) - set(replay.capabilities))
    if missing:
        print(json.dumps({"result": "inconclusive", "missing_capabilities": missing}))
        return 2
    outcome = verdict(c, replay.samples)
    print(json.dumps({"incident": c.incident, "result": outcome}))
    return {"pass": 0, "fail": 1, "inconclusive": 2}[outcome]


PREPARE = '''"""Filter a Farm stream into a minimal replay and verify capture capability."""
import sys
from pathlib import Path

from forge.field_regression import Incident, Replay

case = Incident.model_validate_json(Path(__file__).with_name("case.json").read_bytes())
stream = Replay.model_validate_json(sys.stdin.buffer.read())
selected = [s for s in stream.samples if s.scenario == case.scenario]
missing = sorted(set(case.required_capabilities) - set(stream.capabilities))
if missing:
    raise SystemExit(f"Missing bench capabilities: {missing}")
if len(selected) < case.rule.minimum_samples:
    raise SystemExit(f"Insufficient data for {case.scenario}")
for row in selected:
    if case.rule.signal not in row.signals:
        raise SystemExit(f"Missing signal {case.rule.signal}")
    row.signals = {case.rule.signal: row.signals[case.rule.signal]}
print(Replay(capabilities=stream.capabilities, samples=selected).model_dump_json())
'''


def generate(c: Incident, root: Path) -> dict[str, object]:
    if c.bench_result in {"caught", "unknown"}:
        return {"incident": c.incident, "status": c.bench_result}
    analysis = gaps(c)
    bad, good = verdict(c, c.field), verdict(c, c.control)
    report: dict[str, object] = {
        "incident": c.incident,
        "gaps": analysis,
        "field": bad,
        "control": good,
    }
    if (bad, good) != ("fail", "pass"):
        return {**report, "status": "needs_evidence"}
    raw = json.dumps(c.model_dump(), sort_keys=True, indent=2) + "\n"
    key = hashlib.sha256(raw.encode()).hexdigest()[:16]
    target = root / f"{c.incident}-{key}"
    manifest = {
        "scenario": c.scenario,
        "source": c.field_ref,
        "baseline": c.bench_ref,
        "collect": [c.rule.signal],
        "requires": c.required_capabilities,
        "rule": c.rule.model_dump(),
        "gaps": analysis,
    }
    files = {
        "case.json": raw,
        "bench.json": json.dumps(manifest, indent=2) + "\n",
        f"test_field_{key}.py": TEST,
        "check.py": CHECK,
        "prepare.py": PREPARE,
        "negative.json": Replay(
            capabilities=c.required_capabilities, samples=c.field
        ).model_dump_json(),
        "positive.json": Replay(
            capabilities=c.required_capabilities, samples=c.control
        ).model_dump_json(),
    }
    target.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        dest = target / name
        try:
            with dest.open("x", encoding="utf-8") as stream:
                stream.write(body)
        except FileExistsError:
            if dest.read_text(encoding="utf-8") != body:
                raise ValueError("existing artifact differs") from None
    return {**report, "path": str(target), "status": "draft"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inbox", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if not args.inbox.is_dir():
        parser.error("missing inbox")
    errors = 0
    for path in sorted(args.inbox.glob("*.json")):
        try:
            result = generate(Incident.model_validate_json(path.read_bytes()), args.out)
            print(json.dumps(result))
        except (OSError, ValueError) as exc:
            errors += 1
            print(json.dumps({"source": path.name, "error": type(exc).__name__}))
    return 2 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
