"""Read SARIF 2.1.0 reports: the common format of Semgrep, CodeQL, osv-scanner, Trivy and
most other scanners. Reading only; Forge never runs a scanner."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Finding:
    tool: str
    rule: str
    level: str  # SARIF level: error, warning, note, none
    security_severity: float | None
    path: str
    start: int
    end: int
    message: str


def _norm(uri: str) -> str:
    uri = uri.removeprefix("file://")
    while uri.startswith("./"):
        uri = uri[2:]
    return uri


def _float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _rules(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    tool = run.get("tool") or {}
    drivers = [tool.get("driver") or {}, *(tool.get("extensions") or [])]
    return {str(r.get("id")): r for d in drivers for r in d.get("rules") or [] if r.get("id")}


def _severity(res: dict[str, Any], rule: dict[str, Any]) -> float | None:
    found = _float((res.get("properties") or {}).get("security-severity"))
    return (
        found
        if found is not None
        else _float((rule.get("properties") or {}).get("security-severity"))
    )


def _finding(tool: str, res: dict[str, Any], rules: dict[str, dict[str, Any]]) -> Finding | None:
    """One result at its first file location, or None if it has no file location."""
    rule_id = str(res.get("ruleId") or (res.get("rule") or {}).get("id") or "")
    rule = rules.get(rule_id, {})
    level = res.get("level") or (rule.get("defaultConfiguration") or {}).get("level")
    location = ((res.get("locations") or [{}])[0] or {}).get("physicalLocation") or {}
    uri = (location.get("artifactLocation") or {}).get("uri")
    if not uri:
        return None
    region = location.get("region") or {}
    start = int(region.get("startLine") or 1)
    text = str((res.get("message") or {}).get("text") or rule_id).splitlines()
    summary = text[0][:200] if text else rule_id
    end = int(region.get("endLine") or start)
    severity = _severity(res, rule)
    return Finding(tool, rule_id, str(level or "warning"), severity, _norm(str(uri)), start, end,
                   summary)  # fmt: skip


def load(path: Path) -> list[Finding]:
    """Every result with a file location, in report order."""
    data = json.loads(path.read_text(encoding="utf-8"))
    findings: list[Finding] = []
    for run in data.get("runs") or []:
        tool = str(((run.get("tool") or {}).get("driver") or {}).get("name", "unknown"))
        rules = _rules(run)
        found = (_finding(tool, res, rules) for res in run.get("results") or [])
        findings += [f for f in found if f is not None]
    return findings


def match_path(path: str, candidates: list[str]) -> str | None:
    """The changed file a finding's path refers to (exact, or an absolute path ending in it)."""
    if path in candidates:
        return path
    hits = [c for c in candidates if path.endswith("/" + c)]
    return max(hits, key=len) if hits else None
