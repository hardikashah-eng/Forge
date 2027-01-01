"""Farm incident adapters, gap plans and evidence-based replay verification."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import Field

from forge.field_regression import Incident, Replay, Rule, Sample, gaps, generate, verdict
from forge.hil import Id, Strict


class Coverage(Strict):
    """Trusted requirements and bench inventory, separate from issue text."""

    match: list[Id] = Field(min_length=1)
    scenario: Id
    requirement: Id
    rule: Rule
    control: list[Sample]
    required_capabilities: list[Id]
    bench_ref: Id
    bench_result: str
    bench_scenarios: list[Id] | None
    bench_signals: list[Id] | None
    bench_rules: list[Rule] | None
    bench_capabilities: list[Id] | None


class Proof(Strict):
    case_key: Id
    failing_ref: Id
    fixed_ref: Id
    failing: Replay
    fixed: Replay


def flatten(value: Any) -> str:
    """Extract only text nodes from Jira ADF, comments or ordinary log strings."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(flatten(v) for v in value)
    if isinstance(value, dict):
        return flatten(value.get("text") or value.get("content") or value.get("body"))
    return ""


def normalize(raw: dict[str, Any], catalog: list[Coverage]) -> Incident:
    """Resolve one issue or log export against exactly one approved scenario."""
    if "field_ref" in raw:
        return Incident.model_validate(raw)
    if "fields" in raw:
        f = raw["fields"]
        source = "jira-" + str(raw["key"])
        text = flatten(
            [
                f.get("summary"),
                f.get("description"),
                f.get("comment", {}).get("comments"),
                raw.get("logs"),
            ]
        )
    elif "number" in raw:
        source = "github-" + str(raw["number"])
        text = flatten([raw.get("title"), raw.get("body"), raw.get("comments"), raw.get("logs")])
    else:
        source = "log-" + str(raw["id"])
        text = flatten([raw.get("text"), raw.get("logs")])
    matches = [
        c
        for c in catalog
        if all(
            re.search(r"(?<![\w.-])" + re.escape(term) + r"(?![\w.-])", text, re.I)
            for term in c.match
        )
    ]
    if len(matches) != 1:
        raise ValueError("expected exactly one coverage match")
    match = matches[0]
    field = []
    for line in text.splitlines():
        # Only explicit observations count. Ignore proposed limits and other prose.
        if not line.strip().startswith("OBS "):
            observed = re.search(
                r"\b(?:observed|actual)\s+"
                + re.escape(match.rule.signal)
                + r"\s*[:=]\s*(-?\d+(?:\.\d+)?)\s*"
                + re.escape(match.rule.unit)
                + r"(?=\s|$|[,;])",
                line,
                re.I,
            )
            if observed:
                field.append(
                    Sample(
                        scenario=match.scenario,
                        signals={match.rule.signal: float(observed.group(1))},
                    )
                )
            continue
        event = json.loads(line.strip()[4:])
        sample = Sample.model_validate(event)
        if sample.scenario == match.scenario:
            field.append(sample)
    return Incident.model_validate(
        {
            **match.model_dump(exclude={"match"}),
            "incident": source,
            "field_ref": source,
            "field": field,
        }
    )


TASKS = {
    "data": "collect matching scenario and signals, then run prepare.py",
    "metric": "install the generated requirement check and run both controls",
    "capability": "match a capable Farm worker or implement the missing fixture",
}


def verify(c: Incident, key: str, proof: Proof) -> str:
    if proof.case_key != key or proof.failing_ref == proof.fixed_ref:
        return "unverified"
    for replay in (proof.failing, proof.fixed):
        if not set(c.required_capabilities) <= set(replay.capabilities):
            return "blocked_capability"
    if verdict(c, proof.failing.samples) != "fail":
        return "not_reproduced"
    result = verdict(c, proof.fixed.samples)
    return {"pass": "verified", "fail": "regressed", "inconclusive": "unverified"}[result]


type Runner = Callable[[str, Incident], Proof | None]


def execute(
    c: Incident, root: Path, proofs: Path | None = None, runner: Runner | None = None
) -> dict[str, Any]:
    draft = generate(c, root / "cases")
    if draft["status"] in {"unknown", "caught"}:
        return {
            **draft,
            "plan": ["obtain matched bench result"] if draft["status"] == "unknown" else [],
        }
    analysis = gaps(c)
    tasks = [TASKS.get(k, "retrieve missing inventory: " + k) for k in analysis]
    if not analysis:
        tasks.append("investigate replay fidelity and test execution")
    if draft["status"] != "draft":
        return {**draft, "plan": ["obtain failing field and passing control samples", *tasks]}
    directory = Path(str(draft["path"]))
    key = directory.name
    status = "awaiting_replay"
    path = proofs / (key + ".json") if proofs else None
    if runner is not None:
        proof = runner(key, c.model_copy(deep=True))
        if proof is not None:
            status = verify(c, key, proof)
            (directory / "replay.json").write_text(proof.model_dump_json(indent=2))
    elif path and path.is_file():
        status = verify(c, key, Proof.model_validate_json(path.read_bytes()))
    report = {
        **draft,
        "case_key": key,
        "status": status,
        "plan": []
        if status == "verified"
        else [*tasks, "replay failing and fixed builds on the same scenario"],
    }
    (directory / "plan.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def batch(
    inbox: Path,
    catalog: list[Coverage],
    root: Path,
    proofs: Path | None,
    runner: Runner | None = None,
) -> dict[str, Any]:
    if not inbox.is_dir():
        raise ValueError("inbox does not exist")
    root.mkdir(parents=True, exist_ok=True)
    reports = []
    unique: dict[str, Incident] = {}
    conflicts = set()
    for path in sorted(inbox.glob("*.json")):
        try:
            c = normalize(json.loads(path.read_bytes()), catalog)
            if c.incident in unique and unique[c.incident] != c:
                conflicts.add(c.incident)
            unique[c.incident] = c
        except (ValueError, KeyError, TypeError, AttributeError):
            reports.append(
                {
                    "source": path.name,
                    "status": "needs_input",
                    "plan": ["check source schema, observation and coverage match"],
                }
            )
    for name, case in unique.items():
        if name in conflicts:
            reports.append({"incident": name, "status": "conflicting_inputs"})
            continue
        try:
            reports.append(execute(case, root, proofs, runner))
        except (TimeoutError, ConnectionError):
            reports.append({"incident": name, "status": "runner_unavailable"})
        except ValueError:
            reports.append({"incident": name, "status": "invalid_proof_or_artifact"})
    verified = sum(r["status"] == "verified" for r in reports)
    failures = sum(r["status"] == "regressed" for r in reports)
    n = verified + failures
    summary = {
        "reports": reports,
        "verified": verified,
        "regressed": failures,
        "assessed": n,
        "unresolved": sum(r["status"] not in {"verified", "regressed", "caught"} for r in reports),
        "replay_failure_rate": failures / n if n else None,
    }
    raw = json.dumps(summary, sort_keys=True, indent=2) + "\n"
    digest = hashlib.sha256(raw.encode()).hexdigest()
    (root / f"summary-{digest}.json").write_text(raw)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inbox", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--proofs", type=Path)
    args = parser.parse_args()
    catalog = (
        [Coverage.model_validate(row) for row in json.loads(args.catalog.read_bytes())]
        if args.catalog
        else []
    )
    summary = batch(args.inbox, catalog, args.out, args.proofs)
    print(json.dumps(summary, indent=2))
    return 2 if summary["unresolved"] or summary["regressed"] or not summary["assessed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
