"""Where an unchanged base line sits in the head revision, for matching findings that moved."""

from __future__ import annotations

import difflib
from collections.abc import Callable
from pathlib import Path


def _read_lines(root: Path, path: str) -> list[str]:
    """A file's lines split on ``\\n`` only, as git and the check tools number them."""
    file = root / path
    if not file.is_file():
        return []
    return file.read_text(encoding="utf-8", errors="replace").split("\n")


def build(base_root: Path, head_root: Path) -> Callable[[str, int], int | None]:
    """A map from a base ``(path, line)`` to the head line it moved to, or None if it changed.

    Each file is diffed once, on first use, so a map that is never asked costs nothing.
    """
    cache: dict[str, dict[int, int]] = {}

    def moved_to(path: str, line: int) -> int | None:
        if path not in cache:
            before, after = _read_lines(base_root, path), _read_lines(head_root, path)
            matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
            cache[path] = {
                i + 1 + offset: j + 1 + offset
                for i, j, size in matcher.get_matching_blocks()
                for offset in range(size)
            }
        return cache[path].get(line)

    return moved_to
