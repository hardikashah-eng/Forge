"""``forge propose-standards``: draft standards from the repo's own linter configs."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from forge import adopt, gitutil

OUT_DIR = Path(".forge/standards")


def add_parsers(sub: Any) -> None:
    p = sub.add_parser(
        "propose-standards",
        help="Draft .forge/standards/<language>.proposed.yaml from the repo's linter configs",
    )
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--rev", default="HEAD", help="revision whose configs to read")
    p.add_argument("--out-dir", type=Path, default=OUT_DIR,
                   help="where to write the proposals ('-' to print them)")  # fmt: skip
    p.add_argument("--json", action="store_true", help="print everything found as JSON")


def _cell(text: str) -> str:
    """``text`` kept inside one Markdown table cell: GitHub ends a cell at any ``|``, even
    inside backticks, and a row at a line break."""
    return " ".join(text.splitlines()).replace("|", "\\|")


def _code(text: str) -> str:
    """``text`` as a code span inside one table cell, whatever backticks it holds."""
    if not text:
        return ""
    fence = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    pad = " " if text[0] == "`" or text[-1] == "`" or (text[0] == text[-1] == " ") else ""
    return _cell(f"{fence}{pad}{text}{pad}{fence}")


def _table(proposal: adopt.Proposal) -> list[str]:
    lines = ["| Language | Setting | Value | Source | Status |", "|---|---|---|---|---|"]
    for language, lang in proposal.languages.items():
        for e in lang.entries:
            value = json.dumps(e.value) if not isinstance(e.value, str) else e.value
            lines.append(f"| {language} | {_code(e.setting)} | {_code(value[:60])} | "
                         f"{_code(e.source)} | {e.status} |")  # fmt: skip
    for f in proposal.configs.files:
        if f.status != "read":
            # the whole file: its path under Source and its status under Status, like a setting
            status = ": ".join(filter(None, (f.status, f.note)))
            lines.append(f"| | ({_cell(f.linter)} config) | | {_code(f.path)} | "
                         f"{_cell(status)} |")  # fmt: skip
    return lines


def run(args: argparse.Namespace) -> int | None:
    if args.command != "propose-standards":
        return None
    try:  # a typo'd --rev or a --repo that isn't a checkout: one line, not a traceback
        gitutil.resolve(args.repo, args.rev)
    except gitutil.GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    proposal = adopt.propose(args.repo, args.rev)
    if args.json:
        print(json.dumps(adopt.summary(proposal), indent=2, default=str))
        return 0
    if not proposal.languages:
        print("forge: no linter settings found; Forge's default standards apply",
              file=sys.stderr)  # fmt: skip
        rows = _table(proposal)
        if len(rows) > 2:  # the files it couldn't read, under the header
            print("\n".join(rows), file=sys.stderr)
        return 0
    to_stdout = str(args.out_dir) == "-"
    out_dir = args.out_dir if to_stdout or args.out_dir.is_absolute() else args.repo / args.out_dir
    for language, lang in proposal.languages.items():
        text = adopt.to_yaml(lang, proposal.revision)
        if to_stdout:
            print(text, end="")
            continue
        out = out_dir / f"{language}.proposed.yaml"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"forge: {out}: review it, then save it as .forge/standards/{language}.yaml",
              file=sys.stderr)  # fmt: skip
    for line in _table(proposal):
        print(line, file=sys.stderr)
    return 0
