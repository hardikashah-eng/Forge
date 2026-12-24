"""Check findings and how new ones are told apart from ones already present at the base."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

Kind = Literal["lint", "type", "format", "rule", "integrity", "test"]
Tier = Literal["defect", "hygiene", "cosmetic", "evidence"]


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
        """Identity used to match a finding between base and head (line numbers excluded)."""
        return (self.kind, self.tool, self.code, self.path, self.snippet, self.message)


def split_new(
    base: list[Finding],
    head: list[Finding],
    line_map: Callable[[str, int], int | None] | None = None,
) -> tuple[list[Finding], list[Finding]]:
    """Return (new findings, findings already present at base) for the head revision.

    Matching is a multiset on ``Finding.key()``: if the base had the same finding twice and
    the head has it three times, exactly one is new.

    ``line_map`` says which copies those are. It maps a base ``(path, line)`` to the head line
    that unchanged source line now sits on (None if the line changed or went). A head copy
    sitting where a base copy moved to is the existing one; without a map, or for copies the
    map can't place, copies pair up in line order. Without this, a copy the PR adds above an
    old one would take the old one's place and the new finding would point at the old line.
    """
    ordered = sorted(head, key=lambda f: (f.path, f.line, f.code, f.message))
    remaining = Counter(f.key() for f in base)
    if line_map is not None:
        claimed = _claim_moved(base, ordered, remaining, line_map)
    else:
        claimed = set()
    new: list[Finding] = []
    existing: list[Finding] = []
    for index, finding in enumerate(ordered):
        if index in claimed:
            existing.append(finding)
        elif remaining[finding.key()] > 0:
            remaining[finding.key()] -= 1
            existing.append(finding)
        else:
            new.append(finding)
    return new, existing


def _claim_moved(
    base: list[Finding],
    ordered: list[Finding],
    remaining: Counter[tuple[str, str, str, str, str, str]],
    line_map: Callable[[str, int], int | None],
) -> set[int]:
    """Indexes into ``ordered`` of head copies a base copy moved to, taken off ``remaining``.

    Only keys with more copies at the head than at the base need it: otherwise every head
    copy is existing whichever base copy it pairs with.
    """
    at_head: dict[tuple[str, str, str, str, str, str], list[int]] = {}
    for index, finding in enumerate(ordered):
        at_head.setdefault(finding.key(), []).append(index)
    claimed: set[int] = set()
    for finding in sorted(base, key=lambda f: (f.path, f.line, f.code, f.message)):
        key = finding.key()
        candidates = at_head.get(key, [])
        if not 0 < remaining[key] < len(candidates):
            continue
        moved_to = line_map(finding.path, finding.line)
        for index in candidates:
            if index not in claimed and ordered[index].line == moved_to:
                claimed.add(index)
                remaining[key] -= 1
                break
    return claimed
