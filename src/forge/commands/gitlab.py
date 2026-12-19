"""``forge post-gitlab``: the same verdict as ``forge post``, on a GitLab merge request.

See forge.gitlab and docs/gitlab.md.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from forge import gitlab, platform_post


def add_parsers(sub: Any) -> None:
    """Register ``forge post-gitlab``."""
    gl = sub.add_parser(
        "post-gitlab",
        help="GitLab: post the scorecard on the merge request and set the commit status",
    )
    gl.add_argument("--project", required=True, help="group/project path or numeric id")
    gl.add_argument("--mr", type=int, required=True, help="merge request iid")
    platform_post.add_common_options(gl)


def run(args: argparse.Namespace) -> int | None:
    """Post the verdict on a GitLab merge request."""
    if args.command != "post-gitlab":
        return None
    try:
        api, token = gitlab.settings()
    except gitlab.AuthError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    client = gitlab.Client(api, token, args.project)
    host = platform_post.Host(
        name=f"GitLab MR !{args.mr}",
        comment=lambda text: client.upsert_note(args.mr, text),
        set_status=lambda state, desc: client.set_status(args.sha, state, desc, args.target_url),
        review_status=lambda need: client.review_status(args.mr, args.sha, need),
    )
    return platform_post.post(host, args)
