"""Command line: ``forge check`` scores Compliance for a change and enforces its gate."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from urllib.error import URLError

from forge import compliance, github, report
from forge.gitutil import GitError

_EXIT_ON = {"block": {"block"}, "review": {"review", "block"}, "never": set()}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="forge", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    chk = sub.add_parser("check", help="Score new lint, type and format failures and apply gates")
    chk.add_argument("--repo", type=Path, default=Path("."), help="git repository (default: .)")
    chk.add_argument("--base", required=True, help="base revision, e.g. origin/main")
    chk.add_argument("--head", default="HEAD", help="head revision (default: HEAD)")
    chk.add_argument(
        "--no-merge-base",
        action="store_true",
        help="compare against --base itself instead of its merge base with --head",
    )
    chk.add_argument("--review-below", type=int, default=compliance.DEFAULT_REVIEW_BELOW)
    chk.add_argument(
        "--fail-on",
        choices=sorted(_EXIT_ON),
        default="block",
        help="exit non-zero when the gate reaches this level (default: block)",
    )
    chk.add_argument("--json", action="store_true", help="print the full verdict as JSON")
    chk.add_argument("--markdown-out", type=Path, help="append the Markdown report to this file")
    chk.add_argument(
        "--comment-pr",
        type=int,
        help="post or update the scorecard as a comment on this PR number "
        "(token from FORGE_GITHUB_TOKEN or GITHUB_TOKEN)",
    )
    chk.add_argument(
        "--repository",
        default=os.environ.get("GITHUB_REPOSITORY"),
        help="owner/repo for --comment-pr (default: $GITHUB_REPOSITORY)",
    )
    return parser


def _comment(args: argparse.Namespace, text: str) -> None:
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token or not args.repository:
        print("forge: --comment-pr needs a token and --repository; skipped", file=sys.stderr)
        return
    try:
        url = github.upsert_pr_comment(token, args.repository, args.comment_pr, text)
    except (URLError, OSError, ValueError) as exc:  # never fail the gate over a comment
        print(f"forge: could not comment on PR #{args.comment_pr}: {exc}", file=sys.stderr)
        return
    print(f"forge: scorecard posted to {url}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        verdict = compliance.check(
            args.repo,
            args.base,
            args.head,
            review_below=args.review_below,
            use_merge_base=not args.no_merge_base,
        )
    except GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    text = report.markdown(verdict)
    if args.markdown_out:
        with args.markdown_out.open("a", encoding="utf-8") as fh:
            fh.write(text)
    if args.comment_pr is not None:
        _comment(args, text)
    print(verdict.model_dump_json(indent=2) if args.json else text)
    return 1 if verdict.gate in _EXIT_ON[args.fail_on] else 0


if __name__ == "__main__":
    raise SystemExit(main())
