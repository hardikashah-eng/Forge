"""``forge post-bitbucket``: the same verdict as ``forge post``, on Bitbucket Cloud.

See forge.bitbucket and docs/bitbucket.md.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from forge import bitbucket, platform_post


def add_parsers(sub: Any) -> None:
    bb = sub.add_parser(
        "post-bitbucket",
        help="Bitbucket Cloud: post the scorecard on the PR and set the build status",
    )
    bb.add_argument("--repository", required=True, help="workspace/repo")
    bb.add_argument("--pr", type=int, required=True)
    platform_post.add_common_options(bb)


def run(args: argparse.Namespace) -> int | None:
    if args.command != "post-bitbucket":
        return None
    try:
        auth = bitbucket.auth_header()
    except bitbucket.AuthError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    repo, pr, sha = args.repository, args.pr, args.sha
    host = platform_post.Host(
        name=f"Bitbucket PR #{pr}",
        comment=lambda text: bitbucket.upsert_pr_comment(auth, repo, pr, text),
        set_status=lambda state, desc: bitbucket.set_status(
            auth, repo, sha, state, desc, args.target_url
        ),  # fmt: skip
        review_status=lambda need: bitbucket.review_status(auth, repo, pr, sha, need),
    )
    return platform_post.post(host, args)
