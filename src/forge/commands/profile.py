"""``forge scan-repo`` and ``forge propose-profile``: draft a risk profile for review."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from forge import gitutil, profiling

LIVE = Path(".forge/risk-profile.yaml")


def history_options(p: argparse.ArgumentParser) -> None:
    """The options every command that scans a repository's history takes."""
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--rev", default="HEAD", help="revision to profile (history before it)")
    p.add_argument("--window-days", type=int, default=365)
    p.add_argument("--depth", type=int, default=2, help="directory levels per area")


def add_parsers(sub: Any) -> None:
    for name, help_text in (
        ("scan-repo", "Measure history, churn, fan-in, tests and ownership for every code file"),
        ("propose-profile", "Draft .forge/risk-profile.proposed.yaml for a person to review"),
    ):
        p = sub.add_parser(name, help=help_text)
        history_options(p)
        if name == "scan-repo":
            p.add_argument("--top", type=int, default=15)
            p.add_argument("--json", action="store_true")
        else:
            p.add_argument("--out", type=Path, default=Path(".forge/risk-profile.proposed.yaml"),
                           help="where to write the proposal ('-' for stdout)")  # fmt: skip


def _scan(args: argparse.Namespace, commit: str) -> profiling.Scan:
    return profiling.scan(args.repo, commit, args.window_days, args.depth)


def run(args: argparse.Namespace) -> int | None:
    if args.command not in ("scan-repo", "propose-profile"):
        return None
    try:  # a typo'd --rev or a --repo that isn't a checkout: one line, not a traceback.
        # The commit, not the name: profiling.scan reads a tag object's time as the commit's
        commit = gitutil.resolve(args.repo, args.rev)
    except gitutil.GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if args.command == "scan-repo":
        top = profiling.summary(_scan(args, commit), args.top)
        if args.json:
            print(json.dumps(top, indent=2))
            return 0
        print("| File | Bug fixes | Commits (90 d) | Commits | Used by | Tested | Owned |")
        print("|---|---|---|---|---|---|---|")
        for r in top:
            print(f"| `{r['path']}` | {r['bugfix']} | {r['churn_90d']} | {r['commits']} | "
                  f"{r['fan_in']} | {'yes' if r['tested'] else 'no'} | "
                  f"{'yes' if r['owned'] else 'no'} |")  # fmt: skip
        return 0
    out = args.out if str(args.out) == "-" or args.out.is_absolute() else args.repo / args.out
    if str(args.out) != "-" and out.resolve() == (args.repo / LIVE).resolve():
        print("forge: won't write the live profile; a person saves it after review",
              file=sys.stderr)  # fmt: skip
        return 2
    text = profiling.to_yaml(profiling.propose(_scan(args, commit)))
    if str(args.out) == "-":
        print(text, end="")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"forge: proposed profile written to {out}; review it before saving it as {LIVE}",
          file=sys.stderr)  # fmt: skip
    return 0
