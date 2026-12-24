"""Check findings and how new ones are told apart from ones already present at the base."""

from __future__ import annotations

import re
from collections import Counter
from typing import Literal

from pydantic import BaseModel

Kind = Literal["lint", "type", "format", "rule", "integrity", "test"]
Tier = Literal["defect", "hygiene", "cosmetic", "evidence"]

# A line number written into a message ("already defined on line 4", "from line 1", "lines
# 3-5"). Code that only moved shifts that number, so matching drops it, like ``Finding.line``.
_LINE_REF = re.compile(r"\b(lines?)\s+\d+(?:\s*[-\u2013]\s*\d+)?\b", re.IGNORECASE)


class Finding(BaseModel, frozen=True):
    kind: Kind
    tool: str
    code: str
    path: str
    line: int
    message: str
    snippet: str  # the source line, whitespace-trimmed; lets moved code match
    rule_id: str | None = None
    severity: str | None = None  # standards severity, for kind == "rule"
    tier: Tier | None = None  # set by the scorer: how much the finding should matter

    def key(self) -> tuple[str, str, str, str, str, str]:
        """Identity used to match a finding between base and head (line numbers excluded).

        Line numbers inside the message are left out too: mypy's ``Name "f" already defined
        on line 4`` and ruff's ``Redefinition of unused `os` from line 1`` name another line,
        which moves when code is added above it.
        """
        message = _LINE_REF.sub(lambda m: f"{m.group(1)} N", self.message)
        return (self.kind, self.tool, self.code, self.path, self.snippet, message)


def split_new(base: list[Finding], head: list[Finding]) -> tuple[list[Finding], list[Finding]]:
    """Return (new findings, findings already present at base) for the head revision.

    Matching is a multiset on ``Finding.key()``: if the base had the same finding twice and
    the head has it three times, exactly one is new.
    """
    remaining = Counter(f.key() for f in base)
    new: list[Finding] = []
    existing: list[Finding] = []
    for finding in sorted(head, key=lambda f: (f.path, f.line, f.code, f.message)):
        if remaining[finding.key()] > 0:
            remaining[finding.key()] -= 1
            existing.append(finding)
        else:
            new.append(finding)
    return new, existing
