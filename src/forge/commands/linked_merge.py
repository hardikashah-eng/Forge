"""``forge linked-merge``: linked PRs merge together or not at all.

Reads the change-set verdict (``forge changeset --json``), reads every member PR from
GitHub or GitLab, and holds each member's *Forge linked merge* status until the whole set is
approved, green and mergeable at the scored commits. Forge never merges. See
forge.linked_merge and docs/linked-merge.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from functools import partial
from typing import Any
from urllib.error import URLError

from forge import github, gitlab, linked_merge
from forge.changeset import Changeset


def add_parsers(sub: Any) -> None:
    """Register ``forge linked-merge``."""
    lm = sub.add_parser(
        "linked-merge",
        help="Hold every linked PR's status until the whole change set can merge together",
    )
    lm.add_argument("verdict", type=argparse.FileType("r", encoding="utf-8"),
                    help="JSON from `forge changeset --json`")  # fmt: skip
    lm.add_argument("--min-approvals", type=_min_approvals, default=1,
                    help="approvals each member needs at its head commit "
                    "(default 1, at least 1)")  # fmt: skip
    lm.add_argument("--post", action="store_true",
                    help="set the status and keep a comment on each member")  # fmt: skip
    lm.add_argument("--no-comment", action="store_true", help="with --post: statuses only")
    lm.add_argument("--json", action="store_true", help="print the decision as JSON")
    lm.add_argument("--target-url", help="link shown on the statuses, e.g. the workflow run")
    lm.add_argument("--trusted-creator", action="append",
                    help="GitHub login whose Forge linked merge statuses count "
                    "(repeatable; default github-actions[bot])")  # fmt: skip
    lm.add_argument("--trusted-gitlab-author", action="append", default=[],
                    help="GitLab user whose Forge linked merge statuses count "
                    "(repeatable; default any)")  # fmt: skip
    lm.add_argument("--ignore-check", action="append", default=[],
                    help="a check or status that doesn't count, e.g. the job running this "
                    "command (repeatable)")  # fmt: skip


def _min_approvals(text: str) -> int:
    """``--min-approvals`` for argparse: a whole number, at least 1.

    0 or a negative would mark a member with no approval at all as ready and set its
    *Forge linked merge* status to success, so it is refused (exit 2) before any call.
    """
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def _providers(cs: Changeset, args: argparse.Namespace) -> dict[str, linked_merge.Provider]:
    hosts = {linked_merge.ref_of(m.member).host for m in cs.members}
    ignore = tuple(args.ignore_check)
    providers: dict[str, linked_merge.Provider] = {}
    if "github" in hosts:
        token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            raise ValueError("GitHub members need FORGE_GITHUB_TOKEN or GITHUB_TOKEN")
        trusted = tuple(args.trusted_creator or linked_merge.DEFAULT_TRUSTED)
        providers["github"] = linked_merge.GitHubProvider(
            partial(github._request, token), trusted, ignore
        )
    if "gitlab" in hosts:
        api, gl_token = gitlab.settings()
        providers["gitlab"] = linked_merge.GitLabProvider(
            lambda project: gitlab.Client(api, gl_token, project),
            tuple(args.trusted_gitlab_author),
            ignore,
        )
    return providers


def run(args: argparse.Namespace) -> int | None:
    """Decide, print and (with --post) set the statuses. With --post the statuses are the
    gate, so the command succeeds once they're set; without it, it exits 1 unless the set
    may merge."""
    if args.command != "linked-merge":
        return None
    try:
        with args.verdict as fh:
            cs = Changeset.model_validate(json.load(fh))
        providers = _providers(cs, args)
        states = linked_merge.gather(cs, providers)
        decision = linked_merge.evaluate(cs, states, linked_merge.Rules(args.min_approvals))
        changed = (
            linked_merge.apply(decision, states, providers, args.target_url, not args.no_comment)
            if args.post
            else []
        )
    except (ValueError, gitlab.AuthError, URLError, OSError, KeyError) as exc:
        print(f"forge: linked merge: {exc}", file=sys.stderr)
        return 2
    for line in changed:
        print(f"forge: {line}", file=sys.stderr)
    if args.post and not changed:
        print("forge: every status and comment was already up to date", file=sys.stderr)
    print(decision.model_dump_json(indent=2) if args.json else linked_merge.markdown(decision))
    if args.post:
        return 0
    return 0 if decision.outcome in linked_merge.GOOD else 1
