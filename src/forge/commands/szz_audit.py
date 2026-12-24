"""``forge szz-audit`` and ``forge szz-agreement``: check SZZ labels by hand.

``forge szz-audit`` writes the blamed lines behind every L3 (SZZ) label as JSON lines, with
a digest that is the same on every run, and a seeded sample of the labels as a CSV sheet
for a person to mark. ``forge szz-agreement`` scores the filled sheet.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from forge import outcomes, szz


def add_parsers(sub: Any) -> None:
    """Register ``forge szz-audit`` and ``forge szz-agreement``."""
    p = sub.add_parser("szz-audit", help="Write SZZ links and a sample sheet to check by hand")
    p.add_argument("repo", type=Path, help="a local clone with full history")
    p.add_argument("--head", default="HEAD",
                   help="cutoff: only fixes reachable from this revision count")  # fmt: skip
    p.add_argument("--sample", type=int, default=50, help="labels on the sheet")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--szz-days", type=int, default=365)
    p.add_argument("--max-files", type=int, default=10,
                   help="skip fixes that change more code files than this")  # fmt: skip
    p.add_argument("--bug-issues", type=Path,
                   help="issue numbers labelled as bugs, one per line or a JSON list")  # fmt: skip
    p.add_argument("--out", type=Path, default=Path("szz-audit.csv"))
    p.add_argument("--links-out", type=Path, help="also write every link as JSON lines")
    a = sub.add_parser("szz-agreement", help="Score a filled SZZ audit sheet")
    a.add_argument("sheet", type=Path)


def load_issues(path: Path | None) -> frozenset[int]:
    """Issue numbers from a JSON list or one per line ("#12" or "12")."""
    if path is None:
        return frozenset()
    text = path.read_text(encoding="utf-8").strip()
    items = json.loads(text) if text.startswith("[") else text.split()
    return frozenset(int(str(item).lstrip("#")) for item in items if str(item).strip())


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge szz-audit`` or ``forge szz-agreement``; None for other commands."""
    if args.command == "szz-agreement":
        result = szz.agreement(args.sheet.read_text(encoding="utf-8"))
        print(json.dumps(result.model_dump(mode="json"), sort_keys=True))
        return 0
    if args.command != "szz-audit":
        return None
    links = outcomes.szz_links(args.repo, args.head, args.szz_days, args.max_files,
                               load_issues(args.bug_issues))  # fmt: skip
    if args.links_out:
        args.links_out.write_text(
            "".join(json.dumps(k.model_dump(mode="json"), sort_keys=True) + "\n" for k in links),
            encoding="utf-8",
        )
    rows = szz.audit_rows(links, args.sample, args.seed)
    args.out.write_text(szz.write_audit(rows), encoding="utf-8")
    labels = len({(k.target, k.fix) for k in links})
    print(f"forge: {labels} SZZ labels from {len(links)} blamed lines; {len(rows)} on the sheet "
          f"{args.out}; digest {szz.digest(links)}", file=sys.stderr)  # fmt: skip
    return 0
