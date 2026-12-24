"""Read ``git diff -z --numstat``: paths as they are on disk, a rename as one record.

Without ``-z``, ``--numstat`` C-quotes any path holding a non-ASCII byte, a double quote, a
backslash or a control character (``src/calç.py`` comes back as ``"src/cal\\303\\247.py"``),
and writes a rename as ``old => new`` or ``dir/{a => b}/f``. Neither string names a file on
disk or ends in the file's suffix, so readers that split the line on tabs and kept the third
field miscounted such files. With ``-z`` each record is ``added<TAB>removed<TAB>path<NUL>``,
or ``added<TAB>removed<TAB><NUL>old<NUL>new<NUL>`` for a rename or copy; a binary file has
``-`` for both counts.

How renames count: with ``renames=True`` a renamed file is one record under its new path,
with the lines its content changed; :attr:`Change.old_path` keeps the name it had at the
base, for readers that look at history before the change. With ``renames=False`` it is two
records, the old path removed in full and the new path added in full, which is how
``git diff --no-renames`` (and so the scorecard's own changed files) sees it. Both are
passed to git explicitly, so the counts never depend on the user's ``diff.renames``.

This module imports nothing from Forge, so any module can use it without an import cycle.
(``forge.gitpaths``, proposed separately for ``-z`` name lists, could later be folded in.)
"""

from __future__ import annotations

from typing import NamedTuple


class Change(NamedTuple):
    """One file in a ``--numstat`` diff. ``added``/``removed`` are None for a binary file."""

    path: str
    added: int | None
    removed: int | None
    old_path: str | None = None  # set for a rename or copy: the path at the base

    @property
    def lines(self) -> int:
        """Lines added plus lines removed (0 for a binary file)."""
        return (self.added or 0) + (self.removed or 0)


def diff_args(base: str, head: str, *, renames: bool) -> list[str]:
    """Arguments for ``git diff`` that :func:`parse` reads, with rename detection pinned."""
    detect = "--find-renames" if renames else "--no-renames"
    return ["diff", "-z", "--numstat", detect, base, head]


def _count(field: str) -> int | None:
    return None if field == "-" else int(field)


def parse(raw: str) -> list[Change]:
    """The changes in ``raw``, the output of ``git diff -z --numstat``, in git's order."""
    fields = raw.split("\0")
    if fields[-1] == "":
        fields.pop()  # the empty field after the final NUL
    changes: list[Change] = []
    i = 0
    while i < len(fields):
        added, removed, path = fields[i].split("\t", 2)
        i += 1
        old_path = None
        if not path:  # rename or copy: old and new path follow as fields of their own
            if i + 2 > len(fields):
                raise ValueError("truncated rename record in git diff -z --numstat output")
            old_path, path = fields[i], fields[i + 1]
            i += 2
        changes.append(Change(path, _count(added), _count(removed), old_path))
    return changes
