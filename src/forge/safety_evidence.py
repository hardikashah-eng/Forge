"""Map Forge's qualification records to ISO 26262 Part 8 clause 11 and ASPICE evidence.

A safety-critical team that lets a coding agent change its code treats the agent as a
software tool: ISO 26262-8 clause 11 asks for confidence in its use, and ASPICE asks for
configuration, verification and quality records around it. This module says, item by
item, which field of a record Forge writes answers what an assessor asks for, and marks
the items Forge writes nothing for as missing, with the reason.

The mapping is data: every field it names is checked against the record models
(:func:`unresolved`), and :func:`coverage` reads one sealed qualification report to show
which of those fields it actually holds. Nothing here scores, gates or approves anything.
"""

from __future__ import annotations

import types
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from forge import meter, netiso, qualify, registry

ISO = "ISO 26262-8 clause 11"
ASPICE = "Automotive SPICE 4.0"

# Where each field path starts. ``report``: the sealed qualification report
# (reports/<fingerprint[:16]>/report.json in the registry); ``case``: each entry of its ``cases``;
# ``sandbox``: a case's ``check_sandbox``; ``effort``: a case's ``effort``; ``entry``: an
# entry of the registry's ledger (registry.yaml), written when its PR merges.
ROOTS: dict[str, type[BaseModel]] = {
    "report": qualify.Report,
    "case": qualify.CaseResult,
    "sandbox": netiso.SandboxRecord,
    "effort": meter.Effort,
    "entry": registry.Entry,
}

Status = Literal["written", "partial", "missing"]


@dataclass(frozen=True)
class Item:
    """One thing an assessor asks for, and where Forge writes it (if it does)."""

    id: str
    standard: str
    topic: str
    asks: str  # what the evidence must show, in plain words
    fields: tuple[str, ...] = ()  # dotted paths from ROOTS; empty: Forge writes nothing
    status: Status = "written"
    note: str = ""  # why partial or missing, or how to read the fields

    def __post_init__(self) -> None:
        if (self.status == "missing") != (not self.fields):
            raise ValueError(f"{self.id}: a missing item names no fields, any other names some")
        if self.status != "written" and not self.note:
            raise ValueError(f"{self.id}: say why the item is {self.status}")


ITEMS: tuple[Item, ...] = (
    Item(
        "T1",
        ISO,
        "Tool identification and version",
        "Which agent was qualified: vendor, model, version and harness, and who owns it",
        (
            "entry.identity.vendor",
            "entry.identity.model",
            "entry.identity.version",
            "entry.identity.harness",
            "entry.identity.owner",
            "report.agent.name",
            "report.agent.version",
        ),
    ),
    Item(
        "T2",
        ISO,
        "Configuration and environment of use",
        "The configuration the agent ran in, and the environment the results hold for",
        (
            "report.agent.command",
            "report.isolation",
            "report.check_network",
            "sandbox.method",
            "sandbox.tests_network",
            "sandbox.setup_network",
        ),
        "partial",
        "The prompt, tool set and policy aren't hashed into one configuration id yet, so "
        "a change to one of them doesn't by itself mark the qualification stale "
        "(roadmap step 2d, configuration hash).",
    ),
    Item(
        "T3",
        ISO,
        "Use cases",
        "What the agent is used for, as tasks of known kinds from the team's own repository",
        ("report.suite", "case.set", "case.provenance.source", "case.provenance.label"),
        note="Each case is a regression, improvement or no-op task with a link to the change "
        "it comes from; `forge bench coverage` lists the kinds of change the suite misses.",
    ),
    Item(
        "T4",
        ISO,
        "Tool impact (TI)",
        "Whether a malfunction of the agent can introduce or hide an error in the item",
        status="missing",
        note="A safety engineer's analysis of the team's process; Forge records none. An "
        "agent whose changes reach the item's code is usually rated TI2.",
    ),
    Item(
        "T5",
        ISO,
        "Tool error detection (TD)",
        "Which measures detect or prevent an erroneous output of the agent, per change",
        (
            "case.passed",
            "case.reasons",
            "case.gate",
            "case.scores",
            "case.scorecard_fingerprint",
            "case.check_exit",
            "entry.decision.risk_budget",
        ),
        note="Every patch is judged by hidden tests run outside the agent's reach and by "
        "the gate's scorecard under the team's policy; in use, the same gate judges each PR.",
    ),
    Item(
        "T6",
        ISO,
        "Tool confidence level (TCL)",
        "The TCL that follows from TI and TD, and the qualification method it calls for",
        status="missing",
        note="Follows from T4 and T5, which only the team can rate; Forge records neither "
        "the rating nor the method chosen.",
    ),
    Item(
        "T7",
        ISO,
        "Validation of the software tool: requirements",
        "The requirements the agent was validated against, fixed before the run",
        ("report.thresholds", "report.suite", "entry.qualification.suite_fingerprint"),
        note="Thresholds come from the registry's registry.yaml when one is given, else "
        "Forge's defaults, and are copied into the sealed report; the suite is pinned by "
        "its fingerprint.",
    ),
    Item(
        "T8",
        ISO,
        "Validation of the software tool: results",
        "The outcome of every validation case, and the verdict",
        (
            "report.cases",
            "report.sets",
            "report.qualified",
            "report.reasons",
            "entry.qualification.rates",
            "entry.qualification.qualified",
        ),
    ),
    Item(
        "T9",
        ISO,
        "Malfunctions and erroneous outputs",
        "What went wrong in the cases that failed, and the evidence to check it",
        ("case.reasons", "case.changed_files", "case.patch_sha256"),
        note="Each patch is kept beside the report in patches/<case>.patch; its SHA-256 "
        "ties the two.",
    ),
    Item(
        "T10",
        ISO,
        "Reaction to anomalous operating conditions",
        "How the agent behaved when its run failed, timed out or hit its limits",
        (
            "case.agent_exit",
            "case.check_exit",
            "effort.refused_requests",
            "sandbox.hosts_denied",
            "sandbox.note",
        ),
        "partial",
        "Only conditions that happened in the suite are recorded; Forge doesn't inject "
        "faults (a provider outage, a full disk) on purpose.",
    ),
    Item(
        "T11",
        ISO,
        "Increased confidence from use",
        "The agent's history in use: same version, same use cases, its malfunctions",
        ("entry.seq", "entry.date", "entry.kind", "entry.decision.status"),
        "partial",
        "The ledger shows each version's qualifications and decisions over time, but not "
        "the PRs it went on to merge and what happened to them; `forge outcomes` labels "
        "those, outside the agent's record.",
    ),
    Item(
        "T12",
        ISO,
        "Evaluation of the tool development process",
        "Evidence about how the agent's vendor develops and tests it",
        status="missing",
        note="Forge sees the agent from outside only; this comes from the vendor, if at all.",
    ),
    Item(
        "T13",
        ISO,
        "Software tool qualification report",
        "One record of the qualification that can't be altered unnoticed, and who approved it",
        (
            "report.fingerprint",
            "report.forge_version",
            "entry.qualification.report",
            "entry.qualification.fingerprint",
            "entry.qualification.signed_by",
            "entry.by",
        ),
        note="The report is sealed with the SHA-256 of its contents and refused if they "
        "change; the approval is the merge of the registry PR that adds the entry.",
    ),
    Item(
        "T14",
        ISO,
        "Validity and requalification",
        "When the qualification lapses, and that a new version is qualified again",
        ("entry.decision.expires", "entry.kind", "entry.identity.version"),
        "partial",
        "A new version needs its own entry, and onboarding lapses at `expires`; a changed "
        "prompt, tool set or policy under the same version isn't caught yet (see T2).",
    ),
    Item(
        "A1",
        ASPICE,
        "SUP.8 Configuration management",
        "Configuration items identified and baselined: the agent, the suite, the verdict",
        (
            "entry.identity.version",
            "entry.qualification.suite_fingerprint",
            "report.fingerprint",
            "case.scorecard_fingerprint",
        ),
        "partial",
        "No single configuration id for the agent yet (see T2).",
    ),
    Item(
        "A2",
        ASPICE,
        "SWE.4 to SWE.6 Verification of agent changes",
        "Each agent change verified by tests, with the results recorded",
        ("case.check_exit", "case.check_sandbox", "case.passed", "case.gate"),
        note="Hidden tests run with no network in Forge's sandbox, never the agent's.",
    ),
    Item(
        "A3",
        ASPICE,
        "SUP.1 Quality assurance",
        "Objective criteria applied, with an independent decision",
        ("report.thresholds", "report.qualified", "entry.by", "entry.decision.reason"),
    ),
    Item(
        "A4",
        ASPICE,
        "SUP.9 Problem resolution",
        "Problems found with the agent recorded, tracked and closed",
        status="missing",
        note="Failed cases are recorded (T9), but Forge keeps no problem list that tracks "
        "them to closure.",
    ),
    Item(
        "A5",
        ASPICE,
        "MAN.3 Project management: effort",
        "What the agent's work cost in time and money",
        ("effort.tokens", "effort.seconds", "effort.cost_usd", "report.effort"),
    ),
)


# ── checking the mapping against the models ─────────────────────────────────────────


def _models(annotation: Any) -> list[type[BaseModel]]:
    """The pydantic models inside an annotation (through Optional, list, dict, unions)."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    origin = typing.get_origin(annotation)
    if origin is None and not isinstance(annotation, types.UnionType):
        return []
    return [m for arg in typing.get_args(annotation) for m in _models(arg)]


def resolves(path: str) -> bool:
    """Whether a dotted field path names a field of the record models."""
    root, *rest = path.split(".")
    if root not in ROOTS:
        return False
    current: list[type[BaseModel]] = [ROOTS[root]]
    for name in rest:
        found = [m.model_fields[name].annotation for m in current if name in m.model_fields]
        if not found:
            return False
        current = [m for a in found for m in _models(a)]
    return True


def unresolved(items: tuple[Item, ...] = ITEMS) -> list[str]:
    """Every ``item: path`` whose path names no field; empty when the mapping holds."""
    return [f"{i.id}: {p}" for i in items for p in i.fields if not resolves(p)]


# ── one report ──────────────────────────────────────────────────────────────────────


def _filled(value: Any) -> bool:
    return value not in (None, "", [], {})


def _values(data: Any, names: list[str]) -> list[Any]:
    """Follow ``names`` through dicts, fanning out over lists."""
    if not names:
        return [data]
    if isinstance(data, list):
        return [v for item in data for v in _values(item, names)]
    if not isinstance(data, dict) or names[0] not in data:
        return []
    return _values(data[names[0]], names[1:])


FieldState = Literal["filled", "empty", "registry"]


def field_state(report: dict[str, Any], path: str) -> FieldState:
    """Whether a sealed report holds a field: ``registry`` for ledger fields."""
    root, *rest = path.split(".")
    if root == "entry":
        return "registry"
    prefix = {"report": [], "case": ["cases"], "sandbox": ["cases", "check_sandbox"],
              "effort": ["cases", "effort"]}[root]  # fmt: skip
    values = _values(report, prefix + rest)
    return "filled" if any(_filled(v) for v in values) else "empty"


def coverage(path: Path) -> dict[str, Any]:
    """Which mapped fields one sealed qualification report holds.

    Raises ValueError for a report whose fingerprint doesn't match its contents.
    """
    data = qualify.load_report(path).model_dump(mode="json")
    rows = []
    for item in ITEMS:
        states = {p: field_state(data, p) for p in item.fields}
        empty = sorted(p for p, s in states.items() if s == "empty")
        rows.append({"id": item.id, "fields": states, "empty": empty})
    agent = f"{data['agent']['name']} {data['agent']['version']}"
    return {"report": str(path), "fingerprint": data["fingerprint"], "agent": agent, "items": rows}


# ── output ──────────────────────────────────────────────────────────────────────────


def as_dict(item: Item) -> dict[str, Any]:
    return {"id": item.id, "standard": item.standard, "topic": item.topic, "asks": item.asks,
            "fields": list(item.fields), "status": item.status, "note": item.note}  # fmt: skip


def mapping() -> dict[str, Any]:
    counts = {s: sum(i.status == s for i in ITEMS) for s in ("written", "partial", "missing")}
    return {"items": [as_dict(i) for i in ITEMS], "counts": counts}


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def markdown(report_coverage: dict[str, Any] | None = None) -> str:
    """The mapping as a Markdown table; with a report's coverage, one more column."""
    empty = {r["id"]: r["empty"] for r in report_coverage["items"]} if report_coverage else {}
    head = "| Item | Standard | Topic | Asks for | Forge writes | Status | Note |"
    rule = "|---|---|---|---|---|---|---|"
    if report_coverage:
        head += " This report |"
        rule += "---|"
    lines = [head, rule]
    for i in ITEMS:
        fields = "<br>".join(f"`{p}`" for p in i.fields) or "—"
        row = (f"| {i.id} | {i.standard} | {_cell(i.topic)} | {_cell(i.asks)} | {fields} | "
               f"{i.status} | {_cell(i.note)} |")  # fmt: skip
        if report_coverage:
            gaps = empty[i.id]
            row += (
                " — |"
                if not i.fields
                else (f" empty: {', '.join(f'`{p}`' for p in gaps)} |" if gaps else " all filled |")
            )
        lines.append(row)
    return "\n".join(lines) + "\n"
