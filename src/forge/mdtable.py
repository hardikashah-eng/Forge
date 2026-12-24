"""Text made safe for one cell of a GitHub-flavoured Markdown table.

In a GFM table a ``|`` ends the cell even inside a code span, and a line break ends the
row, so a file name, a member name or a CI check name with either one shifts or splits
the row. GFM's table parser turns ``\\|`` back into ``|`` before it reads code spans, so
the escaped text still shows as written, also inside backticks.
"""

from __future__ import annotations

import re

_TICKS = re.compile(r"`+")


def cell(text: str) -> str:
    """``text`` on one line with every ``|`` escaped, for a plain table cell."""
    return " ".join(str(text).splitlines()).replace("|", "\\|")


def code(text: str) -> str:
    """``text`` as one code span that stays in its table cell.

    The fence is one backtick longer than the longest run of backticks in the text, so a
    backtick in a file name doesn't close the span early; a space pads the text where it
    starts or ends with a backtick (GFM strips one such space from each end).
    """
    body = cell(text)
    if not body:
        return ""
    fence = "`" * (max((len(run) for run in _TICKS.findall(body)), default=0) + 1)
    edges = body[0] + body[-1]
    pad = " " if "`" in edges or (edges == "  " and body.strip()) else ""
    return f"{fence}{pad}{body}{pad}{fence}"
