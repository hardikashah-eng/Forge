"""Read the paths git lists with ``-z``, as they are on disk.

Without ``-z``, ``git diff --name-only``, ``git log --name-only`` and ``git ls-tree
--name-only`` C-quote any path holding a non-ASCII byte, a double quote, a backslash or a
control character: ``src/calç.py`` comes back as ``"src/cal\\303\\247.py"``. That string
names no file, ends in ``.py"`` and matches no language, so history statistics, calibration
and qualification miscounted such files. With ``-z`` git writes raw, NUL-separated paths.

This module imports nothing from Forge, so any module can use it without an import cycle.
"""

from __future__ import annotations


def split_paths(raw: str) -> list[str]:
    """The NUL-separated paths in ``raw`` (the output of a ``-z`` command), in git's order."""
    return [path for path in raw.split("\0") if path]


def log_records(raw: str, start: str = "\x1e") -> list[tuple[str, list[str]]]:
    """(header, paths) per commit of ``git log -z --name-only --format=<start>...``.

    The format must begin with ``start``. With ``-z`` git ends the header with a NUL, then
    a newline, then each path ends with a NUL.
    """
    records: list[tuple[str, list[str]]] = []
    for record in raw.split(start)[1:]:
        header, _, names = record.partition("\0")
        records.append((header, split_paths(names.removeprefix("\n"))))
    return records
