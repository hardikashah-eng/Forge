"""Reusability on repetitive code (generated tables) stays linear in practice.

Scoring SWE-bench patches on astropy stalled for over half an hour in the clone check: for
every window of added tokens it listed every other place that window occurs, and a long
table of identical rows has thousands. The first other occurrence is all it needs.
"""

import time
from pathlib import Path

from forge import scorecard
from tests.test_compliance import _commit, _repo

ROW = "    (0, 0, 0, 0, 0, 0, 0, 0),\n"


def test_a_long_table_of_identical_rows_scores_quickly(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    table = "TABLE = [\n" + ROW * 4000 + "]\n"
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/table.py": table}, "base")
    head = _commit(repo, {"src/pkg/table.py": table.replace("]\n", ROW * 2000 + "]\n")}, "head")
    start = time.monotonic()
    card = scorecard.score(repo, base, head, only=["reusability"])
    assert time.monotonic() - start < 20  # listing every occurrence took 23 s here
    d = card.dimension("reusability")
    assert d is not None and any(i.signal == "clones" for i in d.items)
