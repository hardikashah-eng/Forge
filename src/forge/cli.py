"""Command line: ``forge check`` scores Compliance for a change and enforces its gate."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.error import URLError

from forge import approval, cli_agents, compliance, github, report, scorecard, spec, testrun
from forge.context import open_context
from forge.gitutil import GitError
from forge.policy import ApprovalPolicy
from forge.policy import load as load_policy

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

    ex = sub.add_parser("explain", help="Explain how one dimension's score was calculated")
    ex.add_argument("dimension", help="dimension id, e.g. complexity")
    ex.add_argument("--repo", type=Path, default=Path("."))
    ex.add_argument("--base", required=True)
    ex.add_argument("--head", default="HEAD")
    ex.add_argument("--policy-ref")
    ex.add_argument("--no-merge-base", action="store_true")
    ex.add_argument("--formula", action="store_true", help="also print the locked spec")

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

    bb = sub.add_parser(
        "post-bitbucket",
        help="Bitbucket Cloud: post the scorecard on the PR and set the build status",
    )
    bb.add_argument("--repository", required=True, help="workspace/repo")
    bb.add_argument("--pr", type=int, required=True)
    bb.add_argument("--sha", required=True, help="PR head commit to set the status on")
    bb.add_argument("--scorecard", type=Path, help="JSON from `forge score --json`")
    bb.add_argument("--markdown", type=Path, help="Markdown from `forge score`")
    bb.add_argument("--target-url", help="link shown on the status, e.g. the pipeline")
    bb.add_argument("--fail-on", choices=sorted(_EXIT_ON), default="block")
    bb.add_argument("--policy", type=Path, help="trusted .forge/policy.yaml")
    bb.add_argument("--registry-required", action="store_true")
    bb.add_argument("--agent-check", type=Path, help="JSON from `forge agent check --json`")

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
    except GitError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    text = report.scorecard_markdown(card)
    if args.markdown_out:
        with args.markdown_out.open("a", encoding="utf-8") as fh:
            fh.write(text)
    if args.comment_pr is not None:
        _comment(args, text)
    print(card.model_dump_json(indent=2) if args.json else text)
    return 1 if card.gate in _EXIT_ON[args.fail_on] else 0


def _explain(args: argparse.Namespace) -> int:
    if args.dimension not in scorecard.available():
        print(f"forge: unknown dimension {args.dimension!r}; have {scorecard.available()}")
        return 2
    card = scorecard.score(
        args.repo,
        args.base,
        args.head,
        policy_ref=args.policy_ref,
        only=[args.dimension],
        use_merge_base=not args.no_merge_base,
    )
    result = card.dimension(args.dimension)
    if result is None:
        print(f"forge: {args.dimension} is disabled by policy")
        return 0
    print(report.explain_markdown(result, heading="##"))
    if args.formula and result.spec_path:
        print(spec.read_bytes(result.spec_path).decode("utf-8"))
    return 0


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
        )
    args.out.write_text(evidence.model_dump_json(indent=2), encoding="utf-8")
    for run in evidence.runs:
        counts = {o: sum(1 for r in run.results if r.outcome == o) for o in ("passed", "failed")}
        state = "ran" if run.ran else f"did not run: {run.error}"
        print(f"forge: {run.language} {run.tree}: {state}; {counts}", file=sys.stderr)
    return 0


_ORDER = {"pass": 0, "review": 1, "block": 2}


def _agent_gate(
    path: Path | None, gate: str | None, required: bool = False, risk: int | None = None
) -> tuple[str | None, str]:
    """Raise the gate when the agent registry says the PR's author may not merge, or when
    the PR's Risk is over the agent's risk budget.

    With ``required`` (a registry is configured), a missing or unreadable check result
    blocks: the registry must be reached and verified, never skipped.
    """
    if gate is None:
        return gate, ""
    if path is None or not path.is_file():
        if required:
            return "block", ("> ⛔ **Agent registry:** a registry is configured, but its check "
                             "produced no result (unreachable or failed).\n\n")  # fmt: skip
        return gate, ""
    try:
        check = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return "block", "> ⛔ **Agent registry:** the registry check produced no result.\n\n"
    message = str(check.get("message", ""))
    if not check.get("allowed"):
        level = str(check.get("gate", "block"))
        raised = level if _ORDER.get(level, 2) > _ORDER[gate] else gate
        return raised, f"> ⛔ **Agent registry:** {message}\n\n"
    budget = check.get("risk_budget")
    if budget is not None and risk is not None and risk > int(budget):
        return "block", (f"> ⛔ **Agent registry:** {message}, but this PR's Risk {risk} is over "
                         f"its risk budget of {budget}.\n\n")  # fmt: skip
    return gate, f"> ✅ **Agent registry:** {message}\n\n"


def _approval_policy(path: Path | None) -> ApprovalPolicy:
    """The review-approval rules from a trusted checkout's .forge/policy.yaml."""
    if path is None or not path.is_file():
        return ApprovalPolicy()
    return load_policy(path.parent.parent).policy.gate.review_approval


def _review_status(args: argparse.Namespace, token: str, fingerprint: str) -> tuple[str, str]:
    """A REVIEW verdict stays pending until the exact commit (and verdict) is approved."""
    policy = _approval_policy(args.policy)
    found = github.reviews(token, args.repository, args.pr)
    author = github.pr_author(token, args.repository, args.pr)
    decision = approval.evaluate(found, args.sha, author, policy, fingerprint)
    state = "success" if decision.approved else "pending"
    return state, github.review_description(fingerprint, decision.reason, decision.approved)


def _approve(args: argparse.Namespace) -> int:
    """Re-check approvals after a review, against the verdict the gate last set."""
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("forge: approve needs FORGE_GITHUB_TOKEN or GITHUB_TOKEN", file=sys.stderr)
        return 2
    verdict = github.current_review_verdict(github.statuses(token, args.repository, args.sha))
    if verdict is None:
        print("forge: the gate's current verdict for this commit isn't REVIEW; nothing to do",
              file=sys.stderr)  # fmt: skip
        return 0
    state, description = _review_status(args, token, verdict)
    github.set_status(token, args.repository, args.sha, state, description, args.target_url)
    print(f"forge: status {state} ({description}) on {args.sha[:12]}", file=sys.stderr)
    return 0


def _card(path: Path | None) -> tuple[str | None, dict[str, Any]]:
    """The gate and the scorecard JSON; a missing or malformed card is no verdict."""
    if not path or not path.is_file():
        return None, {}
    try:
        card = json.loads(path.read_text(encoding="utf-8"))
        gate = str(card["gate"])
    except (ValueError, KeyError):
        return None, {}
    return (gate if gate in ("pass", "review", "block") else None), card


def _post_bitbucket(args: argparse.Namespace) -> int:
    from forge import bitbucket

    try:
        auth = bitbucket.auth_header()
    except bitbucket.AuthError as exc:
        print(f"forge: {exc}", file=sys.stderr)
        return 2
    gate, card = _card(args.scorecard)
    risk = next((d.get("score") for d in card.get("dimensions", []) if d.get("id") == "risk"),
                None)  # fmt: skip
    gate, note = _agent_gate(args.agent_check, gate, args.registry_required, risk)
    if args.markdown and args.markdown.is_file() and gate is not None:
        try:
            text = note + args.markdown.read_text(encoding="utf-8")
            url = bitbucket.upsert_pr_comment(auth, args.repository, args.pr, text)
            print(f"forge: scorecard posted to {url}", file=sys.stderr)
        except (URLError, OSError, ValueError) as exc:  # never fail the gate over a comment
            print(f"forge: could not comment on PR #{args.pr}: {exc}", file=sys.stderr)
    state, description = github.status_for(gate, _EXIT_ON[args.fail_on])
    if gate == "review" and "review" not in _EXIT_ON[args.fail_on]:
        rules = _approval_policy(args.policy)
        if rules.required:
            state, description = bitbucket.review_status(
                auth, args.repository, args.pr, args.sha, rules.min_approvals
            )
    bitbucket.set_status(auth, args.repository, args.sha, state, description, args.target_url)
    print(f"forge: status {state} ({description}) on {args.sha[:12]}", file=sys.stderr)
    return 0 if state in ("success", "pending") else 1


def _post(args: argparse.Namespace) -> int:
    token = os.environ.get("FORGE_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("forge: post needs FORGE_GITHUB_TOKEN or GITHUB_TOKEN", file=sys.stderr)
        return 2
    gate: str | None = None
    card: dict[str, Any] = {}
    if args.scorecard and args.scorecard.is_file():
        try:
            card = json.loads(args.scorecard.read_text(encoding="utf-8"))
            gate = str(card["gate"])
        except (ValueError, KeyError):
            gate = None
    if gate not in (None, "pass", "review", "block"):
        gate = None
    risk = next((d.get("score") for d in card.get("dimensions", []) if d.get("id") == "risk"),
                None)  # fmt: skip
    gate, note = _agent_gate(args.agent_check, gate, args.registry_required, risk)
    if args.markdown and args.markdown.is_file() and gate is not None:
        _comment(args, note + args.markdown.read_text(encoding="utf-8"), pr=args.pr)
    state, description = github.status_for(gate, _EXIT_ON[args.fail_on])
    if gate == "review" and "review" not in _EXIT_ON[args.fail_on]:
        state, description = _review_status(args, token, str(card.get("fingerprint", "")))
    github.set_status(token, args.repository, args.sha, state, description, args.target_url)
    print(f"forge: status {state} ({description}) on {args.sha[:12]}", file=sys.stderr)
    return 0 if state in ("success", "pending") else 1  # pending: waiting for a person


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    handled = cli_agents.run(args)
    if handled is not None:
        return handled
    if args.command == "post":
        return _post(args)
    if args.command == "approve":
        return _approve(args)
    if args.command == "post-bitbucket":
        return _post_bitbucket(args)
    if args.command == "tests":
        return _tests_run(args)
    if args.command == "baseline":
        return _baseline(args)
    if args.command == "spec":
        return _spec_verify(args)
    if args.command == "changeset":
        return _changeset(args)
    if args.command == "score":
        return _score(args)
    if args.command == "explain":
        return _explain(args)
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
