"""A repo's Forge configuration that can't be read, said in words a repo owner can act on.

``.forge/policy.yaml`` and ``.forge/standards/<language>.yaml`` are read from the trusted
policy revision. When one doesn't parse as YAML or doesn't fit its schema, scoring can't
start: that is an input error (the CLI exits 2), not a finding about the PR (exit 1).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import yaml
from pydantic import ValidationError


class ConfigError(ValueError):
    """A Forge configuration file at the policy revision can't be used as written."""


@contextmanager
def reading(path: str, revision: str) -> Iterator[None]:
    """Turn a YAML or schema error raised while loading ``path`` into a ``ConfigError``."""
    try:
        yield
    except (yaml.YAMLError, ValidationError) as exc:
        raise describe(path, revision, exc) from exc


def describe(path: str, revision: str, exc: Exception) -> ConfigError:
    """A ``ConfigError`` naming the file, the revision it was read at and each problem."""
    where = f"{path} at {revision[:12]}" if revision else path
    if isinstance(exc, ValidationError):
        problems = [_problem(err) for err in exc.errors()]
    elif isinstance(exc, yaml.YAMLError):
        problems = [_yaml_problem(exc)]
    else:
        problems = [str(exc)]
    lines = [f"{where} isn't a valid Forge configuration:"]
    lines += [f"  - {p}" for p in problems]
    lines.append(
        "  Forge reads it from the policy revision (the target branch unless --policy-ref is "
        "given), so fix it there."
    )
    return ConfigError("\n".join(lines))


def _yaml_problem(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None)
    if mark is None or not problem:
        return f"not valid YAML: {' '.join(str(exc).split())}"
    return f"not valid YAML at line {mark.line + 1}, column {mark.column + 1}: {problem}"


def _problem(err: Any) -> str:
    field = ".".join(str(part) for part in err.get("loc", ())) or "(top level)"
    value = err.get("input")
    kind = err.get("type", "")
    if kind == "extra_forbidden":
        return f"{field}: unknown key"
    if kind == "string_type" and isinstance(value, int | float) and not isinstance(value, bool):
        return (
            f"{field}: {value!r} is a number, not text; quote it (YAML reads 3.10 as the "
            "number 3.1)"
        )
    shown = repr(value)
    if len(shown) > 60:
        shown = shown[:57] + "..."
    return f"{field}: {err.get('msg', 'invalid')} (got {shown})"
