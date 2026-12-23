"""Load the reviewed ``.forge/risk-profile.yaml`` and refuse criticality values that can't be
compared.

Criticality is a number between 0 and 1 (docs/scoring.md). NaN compares false with every
threshold, so a ``.nan`` score would read as *below* ``profile_min_criticality`` and drop a
critical path out of a custom dimension, and it crashes Risk's exact arithmetic with an
unrelated-looking message. A negative score turns Risk negative; one above 1 lifts it past
100. Each of these is refused here, when the profile is read, with the rule that holds it.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:
    from forge.dimensions import DimensionResult
    from forge.policy import GateLevel

PATH = Path(".forge") / "risk-profile.yaml"


class ProfileError(ValueError):
    """The reviewed risk profile can't be used to score: it says which value is wrong."""


def load(policy_tree: Path) -> dict[str, Any] | None:
    """The reviewed profile under ``policy_tree``, or None when there is none.

    Raises ``ProfileError`` when the file doesn't parse, isn't a mapping, or gives a
    ``default`` or rule ``score`` that isn't a number between 0 and 1.
    """
    path = policy_tree / PATH
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ProfileError(f"{PATH.as_posix()} doesn't parse: {str(exc).splitlines()[0]}") from exc
    if not isinstance(data, dict):
        raise ProfileError(f"{PATH.as_posix()} must be a mapping with default and rules")
    problems = problems_in(data)
    if problems:
        raise ProfileError(f"{PATH.as_posix()}: " + "; ".join(problems))
    return data


def problems_in(data: dict[str, Any]) -> list[str]:
    """Every ``default`` or rule ``score`` that isn't a number between 0 and 1."""
    problems = []
    if "default" in data:
        problems += _check("default", data["default"])
    rules = data.get("rules")
    for i, rule in enumerate(rules if isinstance(rules, list) else []):
        if isinstance(rule, dict) and "score" in rule:
            where = f"rules[{i}] ({rule.get('path', '')})"
            problems += _check(f"{where} score", rule["score"])
    return problems


def _check(name: str, value: object) -> list[str]:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        number = math.nan
    if isinstance(value, bool) or not 0 <= number <= 1:  # NaN fails both comparisons
        return [f"{name} is {value!r}; criticality must be a number between 0 and 1"]
    return []


def refuse(result: DimensionResult, on_error: GateLevel, exc: ProfileError) -> DimensionResult:
    """``result`` refused to score on a bad profile, gated as the policy's
    ``on_check_error`` (never a silent pass)."""
    result.score = None
    result.gate = on_error
    result.reasons.append(f"refused to score: {exc}")
    result.incomplete.append(str(exc))
    return result
