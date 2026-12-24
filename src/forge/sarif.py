"""Read SARIF 2.1.0 reports: the common format of Semgrep, CodeQL, osv-scanner, Trivy and
most other scanners. Reading only; Forge never runs a scanner."""

from __future__ import annotations

import json
import urllib.parse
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
    """The file path a SARIF ``artifactLocation.uri`` names.

    SARIF URIs are percent-encoded (CodeQL writes ``my%20file.py`` and ``caf%C3%A9.py``),
    so escapes are decoded to match the file names git reports; text that isn't an escape,
    such as a bare ``%`` from a scanner that doesn't encode, stays as it is.
    """
    uri = urllib.parse.unquote(uri.removeprefix("file://"))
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


def _get(obj: Any, *keys: str | int) -> Any:
    """``obj[k1][k2]…``, or None as soon as a step is missing."""
    for key in keys:
        if isinstance(obj, dict):
            obj = obj.get(str(key))
        elif isinstance(obj, list) and isinstance(key, int) and len(obj) > key:
            obj = obj[key]
        else:
            return None
    return obj


# SARIF 2.1.0 §3.27.9: a result whose ``kind`` is one of these says the rule found no
# problem (it passed, didn't apply, or only reported information). An absent ``kind`` means
# "fail"; "review", "open" and values Forge doesn't know stay findings, so nothing that
# might be a problem is dropped.
NOT_PROBLEMS = frozenset({"pass", "notApplicable", "informational"})


def _finding(tool: str, res: dict[str, Any], rules: dict[str, dict[str, Any]]) -> Finding | None:
    """One result at its first file location, or None if it has no file location or its
    ``kind`` says it isn't a problem."""
    kind = _get(res, "kind")
    if isinstance(kind, str) and kind in NOT_PROBLEMS:
        return None
    location = _get(res, "locations", 0, "physicalLocation")
    uri = _get(location, "artifactLocation", "uri")
    if not uri:
        return None
    rule_id = str(_get(res, "ruleId") or _get(res, "rule", "id") or "")
    rule = rules.get(rule_id, {})
    level = _get(res, "level") or _get(rule, "defaultConfiguration", "level") or "warning"
    severity = _float(_get(res, "properties", "security-severity"))
    if severity is None:
        severity = _float(_get(rule, "properties", "security-severity"))
    start = int(_get(location, "region", "startLine") or 1)
    end = int(_get(location, "region", "endLine") or start)
    text = str(_get(res, "message", "text") or rule_id).splitlines()
    summary = text[0][:200] if text else rule_id
    return Finding(tool, rule_id, str(level), severity, _norm(str(uri)), start, end, summary)


def load(path: Path) -> list[Finding]:
    """Every problem result with a file location, in report order."""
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
