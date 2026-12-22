"""Path glob matching with ``**`` support, identical on every platform."""

from __future__ import annotations

import re
from functools import lru_cache


def _normalise(pattern: str) -> str:
    """The pattern as Forge reads it, written any of the usual ways.

    Every Forge glob is relative to the repository root, so a leading ``./`` or ``/``
    says nothing more and is dropped. A trailing ``/`` names a directory, as in
    ``.gitignore`` and CODEOWNERS, so it covers everything under it: ``vendor/`` is
    ``vendor/**``. Without this, both spellings matched no path at all.
    """
    while pattern.startswith(("./", "/")):
        pattern = pattern[1:] if pattern.startswith("/") else pattern[2:]
    if pattern.endswith("/"):
        pattern = pattern.rstrip("/") + "/**"
    return pattern


@lru_cache(maxsize=512)
def _compile(pattern: str) -> re.Pattern[str]:
    pattern = _normalise(pattern)
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def match(path: str, pattern: str) -> bool:
    """Return True if a forward-slash relative ``path`` matches ``pattern``."""
    return _compile(pattern).match(path) is not None


def match_any(path: str, patterns: list[str]) -> bool:
    return any(match(path, p) for p in patterns)
