"""Command line: ``forge check`` scores Compliance for a change and enforces its gate."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.error import URLError

from forge import (
    approval,
    cli_agents,
    commands,
    compliance,
    github,
    netiso,
    platform_post,
    report,
    scorecard,
    spec,
    testrun,
)
from forge.configerror import ConfigError
from forge.context import open_context
from forge.github_errors import guard_github_calls
from forge.gitutil import GitError

_EXIT_ON = platform_post.EXIT_ON
_agent_gate = platform_post.agent_gate
_approval_policy = platform_post.approval_policy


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
    chk.add_argument(
        "--policy-ref",
        help="trusted revision whose .forge/ standards and policy apply "
        "(default: --base as given, i.e. the target branch tip)",
    )
    chk.add_argument(
        "--review-below", type=int, help="override the policy's review threshold (default 80)"
    )
    chk.add_argument(
        "--fail-on",
        choices=sorted(_EXIT_ON),
        default="block",
        help="exit non-zero when the gate reaches this level (default: block)",
    )
    chk.add_argument(
        "--allow-exec",
        action="store_true",
        help="may run the PR's code (Rust builds, build scripts); sandbox jobs only",
    )
    chk.add_argument("--test-evidence", type=Path, help="JSON from `forge tests run`")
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
    sc = sub.add_parser("score", help="Score every scorecard dimension and apply the gates")
    sc.add_argument("--repo", type=Path, default=Path("."))
    sc.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    sc.add_argument("--head", default="HEAD")
    sc.add_argument("--policy-ref", help="trusted revision for .forge/ (default: --base)")
    sc.add_argument("--only", nargs="*", help="score only these dimensions")
    sc.add_argument("--no-merge-base", action="store_true")
    sc.add_argument(
        "--allow-exec",
        action="store_true",
        help="may run the PR's code (Rust builds, build scripts); sandbox jobs only",
    )
    sc.add_argument("--test-evidence", type=Path, help="JSON from `forge tests run`")
    sc.add_argument("--fail-on", choices=sorted(_EXIT_ON), default="block")
    sc.add_argument("--json", action="store_true", help="print the scorecard as JSON")
    sc.add_argument("--markdown-out", type=Path, help="append the Markdown report to this file")
    sc.add_argument("--comment-pr", type=int, help="post or update the scorecard on this PR")
    sc.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"))
    commands.add_score_options(sc)

    ex = sub.add_parser("explain", help="Explain how one dimension's score was calculated")
    ex.add_argument("dimension", help="dimension id, e.g. complexity")
    ex.add_argument("--repo", type=Path, default=Path("."))
    ex.add_argument("--base", required=True)
    ex.add_argument("--head", default="HEAD")
    ex.add_argument("--policy-ref")
    ex.add_argument("--no-merge-base", action="store_true")
    ex.add_argument("--formula", action="store_true", help="also print the locked spec")
    # The evidence `forge score` was given, so the explanation shows the score it posted.
    ex.add_argument("--allow-exec", action="store_true",
                    help="as `forge score --allow-exec`: may run the PR's code")  # fmt: skip
    ex.add_argument("--test-evidence", type=Path, help="JSON from `forge tests run`")
    ex.add_argument("--sarif", type=Path, nargs="+",
                    help="trusted scanner reports for the Security dimension")  # fmt: skip

    sv = sub.add_parser("spec", help="Locked scoring specs")
    sv_sub = sv.add_subparsers(dest="spec_command", required=True)
    verify = sv_sub.add_parser(
        "verify", help="Fail if --head edits or deletes a spec file that exists at --base"
    )
    verify.add_argument("--repo", type=Path, default=Path("."))
    verify.add_argument("--base", required=True)
    verify.add_argument("--head", default="HEAD")

    cli_agents.add_parsers(sub)

    tr = sub.add_parser("tests", help="Trusted test evidence")
    tr_sub = tr.add_subparsers(dest="tests_command", required=True)
    run_p = tr_sub.add_parser(
        "run",
        help="Run the tests at base and head with the target branch's tests and config",
        description="Runs code from the PR. Use it in a sandbox job with no secrets, "
        "ideally with --sandbox-user.",
    )
    run_p.add_argument("--repo", type=Path, default=Path("."))
    run_p.add_argument("--base", required=True, help="target branch, e.g. origin/main")
    run_p.add_argument("--head", default="HEAD")
    run_p.add_argument("--policy-ref", help="trusted revision for .forge/ (default: --base)")
    run_p.add_argument("--out", type=Path, required=True, help="where to write the evidence")
    run_p.add_argument("--allow-exec", action="store_true", help="required: tests run PR code")
    run_p.add_argument("--sandbox-user", help="run everything as this unprivileged user")
    run_p.add_argument("--language", action="append", help="only these languages")
    run_p.add_argument("--timeout", type=int, default=1800, help="seconds per command")
    run_p.add_argument(
        "--network",
        choices=["isolated", "open"],
        default="isolated",
        help="isolated (default): the tests run with no network; open: the old behaviour",
    )
    run_p.add_argument(
        "--setup-network",
        choices=["allowlist", "none", "open"],
        default="allowlist",
        help="setup's network: package indexes only (default), none, or open",
    )
    run_p.add_argument(
        "--setup-allow-host",
        action="append",
        default=[],
        metavar="HOST",
        help="another host setup may reach on port 443 (*.example.com: its subdomains)",
    )
    run_p.add_argument(
        "--network-fallback",
        choices=["auto", "refuse", "warn"],
        default="auto",
        help="with no namespace: refuse, or run as untrusted evidence (warn); "
        "auto refuses with --sandbox-user and warns without",
    )

    post = sub.add_parser(
        "post",
        help="Post a scorecard made by `forge score` and set the gate's commit status",
        description="Used by the reporting job of the gate workflow, which never touches PR "
        "code: it reads the scoring job's JSON and Markdown and talks to GitHub.",
    )
    post.add_argument("--repository", required=True, help="owner/repo")
    post.add_argument("--pr", type=int, required=True)
    post.add_argument("--sha", required=True, help="PR head commit to set the status on")
    post.add_argument("--scorecard", type=Path, help="JSON from `forge score --json`")
    post.add_argument("--markdown", type=Path, help="Markdown from `forge score`")
    post.add_argument("--target-url", help="link shown on the status, e.g. the run")
    post.add_argument("--fail-on", choices=sorted(_EXIT_ON), default="block")
    post.add_argument("--policy", type=Path,
                      help="trusted .forge/policy.yaml (review approval rules)")  # fmt: skip
    post.add_argument("--registry-required", action="store_true",
                      help="a registry is configured: a missing check result blocks")  # fmt: skip
    post.add_argument("--agent-check", type=Path,
                      help="JSON from `forge agent check`: an agent that isn't onboarded "
                      "raises the gate")  # fmt: skip

    ap = sub.add_parser(
        "approve",
        help="After a PR review: turn a REVIEW status green if that commit is approved",
    )
    ap.add_argument("--repository", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--policy", type=Path, help="trusted .forge/policy.yaml")
    ap.add_argument("--target-url")

    cs = sub.add_parser(
        "changeset", help="Score linked PRs across repos together and gate them as one change"
    )
    cs.add_argument("manifest", type=Path, help="YAML: link and members (repo, base, head)")
    cs.add_argument("--fail-on", choices=sorted(_EXIT_ON), default="block")
    cs.add_argument("--json", action="store_true")
    cs.add_argument(
        "--comment", action="store_true", help="post the change-set result on every member PR"
    )

    base = sub.add_parser(
        "baseline", help="Score a project's recent merged PRs N times and check reproducibility"
    )
    base.add_argument("urls", nargs="+", help="git URLs of projects to baseline")
    base.add_argument("--count", type=int, default=20, help="merged PRs per project")
    base.add_argument("--runs", type=int, default=3, help="times to score each PR")
    base.add_argument("--out", type=Path, default=Path("baseline"), help="output directory")
    commands.add_post_options(post)
    commands.add_parsers(sub)
    return parser


def _baseline(args: argparse.Namespace) -> int:
    from forge import baseline

    results, report_path = baseline.run(args.urls, args.count, args.runs, args.out)
    unstable = [r for r in results if not r.reproducible]
    print(f"forge: scored {len(results)} PRs x{args.runs}; report at {report_path}")
    if unstable:
        print(f"forge: {len(unstable)} PR(s) were not reproducible", file=sys.stderr)
        return 1
    return 0


def _changeset(args: argparse.Namespace) -> int:
    from forge import changeset

    result = changeset.score_changeset(changeset.load_manifest(args.manifest))
    text = changeset.markdown(result)
    if args.comment:
        token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
        for m in result.members:
            if not (token and m.member.repository and m.member.pr):
                continue
            try:
                url = github.upsert_pr_comment(
                    token, m.member.repository, m.member.pr, text, github.CHANGESET_MARKER
                )
                print(f"forge: change set posted to {url}", file=sys.stderr)
            except (URLError, OSError, ValueError) as exc:
                print(f"forge: could not comment on {m.member.repository}#{m.member.pr}: {exc}",
                      file=sys.stderr)  # fmt: skip
    print(result.model_dump_json(indent=2) if args.json else text)
    return 1 if result.gate in _EXIT_ON[args.fail_on] else 0


def _spec_verify(args: argparse.Namespace) -> int:
    try:
        violations = spec.verify_immutable(args.repo, args.base, args.head)
    except spec.SpecError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    if violations:
        print("forge: locked scoring specs were changed:", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        print("Add a new version (e.g. <id>.v2.md) instead; see spec/README.md.", file=sys.stderr)
        return 1
    print("forge: locked scoring specs unchanged")
    return 0


def _score(args: argparse.Namespace) -> int:
    commands.before_score(args)
    try:
        card = scorecard.score(
            args.repo,
            args.base,
            args.head,
            policy_ref=args.policy_ref,
            only=args.only,
            use_merge_base=not args.no_merge_base,
            allow_exec=args.allow_exec,
            test_evidence=_evidence(args),
        )
    except (GitError, ConfigError) as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    text = report.scorecard_markdown(card) + commands.score_extras(args, card)
    if args.markdown_out:
        with args.markdown_out.open("a", encoding="utf-8") as fh:
            fh.write(text)
    if args.comment_pr is not None:
        _comment(args, text)
    print(card.model_dump_json(indent=2) if args.json else text)
    return 1 if card.gate in _EXIT_ON[args.fail_on] else 0


def _explain(args: argparse.Namespace) -> int:
    if args.dimension not in scorecard.available():
        print(f"forge: unknown dimension {args.dimension!r}; have {scorecard.available()}",
              file=sys.stderr)  # fmt: skip
        return 2
    if args.sarif:  # as `forge score --sarif` (commands/evidence.py): one process per run
        os.environ["FORGE_SARIF"] = os.pathsep.join(str(p) for p in args.sarif)
    card = scorecard.score(
        args.repo,
        args.base,
        args.head,
        policy_ref=args.policy_ref,
        only=[args.dimension],
        use_merge_base=not args.no_merge_base,
        allow_exec=args.allow_exec,
        test_evidence=_evidence(args),
    )
    result = card.dimension(args.dimension)
    if result is None:
        print(f"forge: {args.dimension} is disabled by policy")
        return 0
    print(report.explain_markdown(result, heading="##"))
    if args.formula and result.spec_path:
        print(scorecard.definition(args.repo, card.policy_revision, result))
    return 0


def _input_errors(run: Callable[[argparse.Namespace], int], args: argparse.Namespace) -> int:
    """Run a command; a revision git can't resolve is an input error (exit 2), not a crash."""
    try:
        return run(args)
    except GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2


def _comment(args: argparse.Namespace, text: str, pr: int | None = None) -> None:
    pr_number = pr if pr is not None else args.comment_pr
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token or not args.repository:
        print("forge: --comment-pr needs a token and --repository; skipped", file=sys.stderr)
        return
    try:
        url = github.upsert_pr_comment(token, args.repository, pr_number, text)
    except (URLError, OSError, ValueError) as exc:  # never fail the gate over a comment
        print(f"forge: could not comment on PR #{pr_number}: {exc}", file=sys.stderr)
        return
    print(f"forge: scorecard posted to {url}", file=sys.stderr)


def _evidence(args: argparse.Namespace) -> testrun.Evidence | None:
    path = getattr(args, "test_evidence", None)
    return testrun.load(path) if path else None


def _network_policy(args: argparse.Namespace) -> netiso.NetworkPolicy:
    """The sandbox's network policy from ``forge tests run``'s options."""
    return netiso.NetworkPolicy(
        tests="none" if args.network == "isolated" else "open",
        setup=args.setup_network,
        extra_hosts=args.setup_allow_host,
        fallback=args.network_fallback,
    )


def _tests_run(args: argparse.Namespace) -> int:
    if not args.allow_exec:
        print("forge: tests run the PR's code; pass --allow-exec (in a sandbox job)",
              file=sys.stderr)  # fmt: skip
        return 2
    with open_context(args.repo, args.base, args.head, args.policy_ref) as ctx:
        changed = {ctx.language_of(p) for p in ctx.changed + ctx.deleted}
        languages = {
            lang: ctx.standards[lang]
            for lang in sorted(x for x in changed if x is not None)
            if not args.language or lang in args.language
        }
        evidence = testrun.collect(
            ctx.base_tree,
            ctx.head_tree,
            languages,
            (ctx.compare_sha, ctx.head_sha, ctx.policy_sha),
            sandbox_user=args.sandbox_user,
            timeout=args.timeout,
            network=_network_policy(args),
        )
    args.out.write_text(evidence.model_dump_json(indent=2), encoding="utf-8")
    for run in evidence.runs:
        counts = {o: sum(1 for r in run.results if r.outcome == o) for o in ("passed", "failed")}
        state = "ran" if run.ran else f"did not run: {run.error}"
        box = run.sandbox
        net = f"; network: tests {box.tests_network} ({box.method})" if box else ""
        print(f"forge: {run.language} {run.tree}: {state}; {counts}{net}", file=sys.stderr)
    return 0


def _review_status(args: argparse.Namespace, token: str, fingerprint: str) -> tuple[str, str]:
    """A REVIEW verdict stays pending until the exact commit (and verdict) is approved."""
    policy = _approval_policy(args.policy)
    found = github.reviews(token, args.repository, args.pr)
    author = github.pr_author(token, args.repository, args.pr)
    decision = approval.evaluate(found, args.sha, author, policy, fingerprint)
    state = "success" if decision.approved else "pending"
    return state, github.review_description(fingerprint, decision.reason, decision.approved)


@guard_github_calls
def _approve(args: argparse.Namespace) -> int:
    """Re-check approvals after a review, against the verdict the gate last set."""
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("forge: approve needs FORGE_GITHUB_TOKEN or GITHUB_TOKEN", file=sys.stderr)
        return 2
    creators = _approval_policy(args.policy).status_creators
    entries = github.statuses(token, args.repository, args.sha)
    verdict = github.current_review_verdict(entries, creators)
    if verdict is None:
        print("forge: the gate's current verdict for this commit isn't REVIEW; nothing to do",
              file=sys.stderr)  # fmt: skip
        return 0
    state, description = _review_status(args, token, verdict)
    github.set_status(token, args.repository, args.sha, state, description, args.target_url)
    print(f"forge: status {state} ({description}) on {args.sha[:12]}", file=sys.stderr)
    return 0


@guard_github_calls
def _post(args: argparse.Namespace) -> int:
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("forge: post needs FORGE_GITHUB_TOKEN or GITHUB_TOKEN", file=sys.stderr)
        return 2
    gate, card = platform_post.read_card(args.scorecard)
    risk = platform_post.risk_of(card)
    gate, note = _agent_gate(args.agent_check, gate, args.registry_required, risk)
    note += commands.post_note(args, token, gate)
    if args.markdown and args.markdown.is_file() and gate is not None:
        _comment(args, note + args.markdown.read_text(encoding="utf-8"), pr=args.pr)
    state, description = github.status_for(gate, _EXIT_ON[args.fail_on])
    if gate == "review" and "review" not in _EXIT_ON[args.fail_on]:
        state, description = _review_status(args, token, str(card.get("fingerprint", "")))
    state, description = commands.adjust_status(args, gate, state, description)
    github.set_status(token, args.repository, args.sha, state, description, args.target_url)
    print(f"forge: status {state} ({description}) on {args.sha[:12]}", file=sys.stderr)
    return 0 if state in ("success", "pending") else 1  # pending: waiting for a person


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    handled = cli_agents.run(args)
    if handled is None:
        handled = commands.run(args)
    if handled is not None:
        return handled
    if args.command == "post":
        return _post(args)
    if args.command == "approve":
        return _approve(args)
    if args.command == "tests":
        return _input_errors(_tests_run, args)
    if args.command == "baseline":
        return _baseline(args)
    if args.command == "spec":
        return _spec_verify(args)
    if args.command == "changeset":
        return _changeset(args)
    if args.command == "score":
        return _score(args)
    if args.command == "explain":
        return _input_errors(_explain, args)
    try:
        verdict = compliance.check(
            args.repo,
            args.base,
            args.head,
            policy_ref=args.policy_ref,
            review_below=args.review_below,
            use_merge_base=not args.no_merge_base,
            allow_exec=args.allow_exec,
            test_evidence=_evidence(args),
        )
    except (GitError, ConfigError) as exc:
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
