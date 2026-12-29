"""`forge agent …`, `forge registry …` and `forge suite …`: onboarding agents on evidence.

forge registry init    --registry DIR --name ORG
forge agent register   --registry DIR --name A --version V --owner TEAM --login BOT ...
forge agent qualify    --agent "CMD" --name A --version V --suite DIR --out OUT
forge agent onboard    --registry DIR --report OUT [--tier T --risk-budget N]
forge agent requalify  (the same as onboard, for an agent that was onboarded before)
forge agent suspend|retire --registry DIR --name A --reason "..."
forge agent list|show|compare|check|record --registry DIR ...
forge registry verify  --registry DIR [--base REV]
forge suite verify     --repo DIR --base REV [--head REV]
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path
from typing import Any

from forge import agent_compare, meter, qualify, registry, suite
from forge.registry import RegistryError


def add_parsers(sub: Any) -> None:
    """Register the agent, registry and suite commands on the top-level parser."""
    agent = sub.add_parser("agent", help="Qualify, onboard and track coding agents")
    a = agent.add_subparsers(dest="agent_command", required=True)

    def reg(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--registry", type=Path, required=True, help="the registry checkout")
        p.add_argument("--by", default=getpass.getuser(), help="who is making this entry")
        p.add_argument("--commit", metavar="BRANCH",
                       help="commit the entry on this new branch, ready for a PR")  # fmt: skip
        return p

    p = reg(a.add_parser("register", help="Step 1: record an agent's identity and owner"))
    p.add_argument("--name", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--owner", required=True, help="accountable person or team")
    p.add_argument("--login", action="append", required=True,
                   help="account its PRs come from (repeatable)")  # fmt: skip
    p.add_argument("--vendor", default="")
    p.add_argument("--model", default="")
    p.add_argument("--harness", default="")

    q = a.add_parser("qualify", help="Step 2: run an agent on a qualification suite")
    q.add_argument("--agent", required=True, help="launch command, run in each case's checkout")
    q.add_argument("--name", required=True)
    q.add_argument("--version", required=True)
    q.add_argument("--vendor", default="")
    q.add_argument("--model", default="")
    q.add_argument("--suite", type=Path, action="append", required=True,
                   help="suite directory (repeat for a public and a private suite)")  # fmt: skip
    q.add_argument("--out", type=Path, required=True, help="where the report is written")
    q.add_argument("--sandbox-user", help="run the agent as this unprivileged user")
    q.add_argument("--pricing", type=Path, help="pinned price table (see pricing/README.md)")
    q.add_argument("--registry", type=Path, help="use this registry's thresholds")
    q.add_argument("--pass-env", action="append", default=[],
                   help="environment variable to pass to the agent, e.g. an API key")  # fmt: skip
    q.add_argument("--case", action="append", help="run only these case ids")
    q.add_argument("--sign-key", type=Path, help="SSH key to sign the report with")

    for name, text in (("onboard", "Step 3: add a qualification entry from a report"),
                       ("requalify", "Re-onboard after a new version or expiry")):  # fmt: skip
        o = reg(a.add_parser(name, help=text))
        o.add_argument("--report", type=Path, required=True, help="the qualify --out directory")
        o.add_argument("--tier")
        o.add_argument("--risk-budget", type=int, help="highest Risk score its PRs may carry")
        o.add_argument("--signed-by", help="principal that signed the report")
        o.add_argument("--record-rejection", action="store_true",
                       help="record a failed qualification as a rejection")  # fmt: skip

    for name in ("suspend", "retire"):
        s = reg(a.add_parser(name, help=f"{name.capitalize()} an agent (needs a reason)"))
        s.add_argument("--name", required=True)
        s.add_argument("--reason", required=True)

    ls = a.add_parser("list", help="Every agent with its status, tier and expiry")
    ls.add_argument("--registry", type=Path, required=True)
    ls.add_argument("--json", action="store_true")
    sh = a.add_parser("show", help="One agent's full history and track record")
    sh.add_argument("name")
    sh.add_argument("--registry", type=Path, required=True)
    sh.add_argument("--json", action="store_true")
    cp = a.add_parser("compare", help="Agents side by side: results, cost, time")
    from forge.commands import bench

    cp.add_argument("names", nargs="*")
    cp.add_argument("--registry", type=Path)
    bench.options(cp)
    ck = a.add_parser("check", help="May this PR author's PRs merge? (used by the gate)")
    ck.add_argument("--registry", type=Path, required=True)
    ck.add_argument("--login", required=True)
    ck.add_argument("--version", help="the agent version the PR declares")
    ck.add_argument("--json", action="store_true")
    rc = a.add_parser("record", help="Step 5: append a merged PR to an agent's track record")
    rc.add_argument("--registry", type=Path, required=True)
    rc.add_argument("--name", required=True)
    rc.add_argument("--repository", required=True)
    rc.add_argument("--pr", type=int, required=True)
    rc.add_argument("--scorecard", type=Path, required=True, help="forge score --json output")
    rc.add_argument("--effort", type=Path, help="effort JSON (tokens, cost, time, iterations)")

    r = sub.add_parser("registry", help="Create and verify an agent registry")
    rs = r.add_subparsers(dest="registry_command", required=True)
    ri = rs.add_parser("init", help="Create a registry")
    ri.add_argument("--registry", type=Path, required=True)
    ri.add_argument("--name", required=True)
    rv = rs.add_parser("verify", help="Fail if the registry breaks its rules (for its CI)")
    rv.add_argument("--registry", type=Path, required=True)
    rv.add_argument("--base", help="the target branch; entries there may not change")
    rv.add_argument("--head", default="HEAD")

    st = sub.add_parser("suite", help="Qualification suites")
    ss = st.add_subparsers(dest="suite_command", required=True)
    sv = ss.add_parser("verify", help="Fail if a merged suite was changed (add a new version)")
    sv.add_argument("--repo", type=Path, default=Path("."))
    sv.add_argument("--base", required=True)
    sv.add_argument("--head", default="HEAD")
    sc = ss.add_parser("show", help="A suite's cases and fingerprint")
    sc.add_argument("path", type=Path)


def run(args: argparse.Namespace) -> int | None:
    """Run an agent, registry or suite command; None if ``args`` is some other command."""
    handlers = {"agent": _agent, "registry": _registry, "suite": _suite}
    handler = handlers.get(args.command)
    if handler is None:
        return None
    try:
        return handler(args)
    except (RegistryError, suite.SuiteError, ValueError) as err:
        print(f"forge: {err}", file=sys.stderr)
        return 2


def _done(args: argparse.Namespace, path: Path, message: str) -> int:
    print(f"forge: wrote {path}", file=sys.stderr)
    if getattr(args, "commit", None):
        registry.git_commit(args.registry, message, args.commit)
        print(f"forge: committed on branch {args.commit}; push it and open a PR for review",
              file=sys.stderr)  # fmt: skip
    return 0


def _agent(args: argparse.Namespace) -> int:
    cmd = args.agent_command
    if cmd == "register":
        identity = registry.Identity(vendor=args.vendor, model=args.model, version=args.version,
                                     harness=args.harness, owner=args.owner,
                                     logins=args.login)  # fmt: skip
        path = registry.register(args.registry, args.name, identity, args.by)
        return _done(args, path, f"Register agent {args.name} {args.version}")
    if cmd == "qualify":
        return _qualify(args)
    if cmd in ("onboard", "requalify"):
        if cmd == "requalify":
            report = qualify.load_report(args.report / "report.json")
            current = registry.status(args.registry, report.agent.name)
            if current is None or current.qualification is None:
                raise RegistryError(f"{report.agent.name} was never qualified; use onboard")
        path = registry.onboard(args.registry, args.report, args.by, args.tier,
                                args.risk_budget, args.record_rejection,
                                args.signed_by)  # fmt: skip
        entry = registry.entries(args.registry)[-1]
        print(f"forge: {entry.agent}: {entry.decision.status} ({entry.decision.reason})",
              file=sys.stderr)  # fmt: skip
        return _done(args, path, f"{cmd.capitalize()} agent {entry.agent}: "
                     f"{entry.decision.status}")  # fmt: skip
    if cmd in ("suspend", "retire"):
        path = registry.change_status(args.registry, args.name, cmd, args.reason, args.by)
        return _done(args, path, f"{cmd.capitalize()} agent {args.name}: {args.reason}")
    if cmd == "list":
        return _list(args)
    if cmd == "show":
        return _show(args)
    if cmd == "compare":
        if args.agents or args.repo:
            from forge.commands import bench

            if args.registry or args.names:
                raise ValueError("choose registry comparison or repository benchmarking")
            return bench.launch(args)
        if not args.registry or not args.names:
            raise ValueError("specify --registry and names or --agents")
        print(compare_markdown(args.registry, args.names))
        return 0
    if cmd == "check":
        result = registry.check(args.registry, args.login, args.version)
        print(result.model_dump_json(indent=2) if args.json else result.message)
        return 0 if result.allowed else 1
    if cmd == "record":
        line = registry.track_line(args.scorecard, args.effort, args.repository, args.pr)
        path = registry.record(args.registry, args.name, line)
        print(f"forge: appended PR #{args.pr} to {path}", file=sys.stderr)
        return 0
    raise ValueError(f"unknown agent command {cmd}")


def _qualify(args: argparse.Namespace) -> int:
    agent = qualify.AgentSpec(name=args.name, version=args.version, command=args.agent,
                              vendor=args.vendor, model=args.model)  # fmt: skip
    thresholds = registry.load_config(args.registry).thresholds if args.registry else None
    pricing = meter.load_pricing(args.pricing) if args.pricing else None
    suites = [suite.load(path) for path in args.suite]
    reports = []
    for s in suites:
        out = args.out if len(suites) == 1 else args.out / f"{s.name}.v{s.version}"
        report = qualify.qualify(agent, s, out, args.sandbox_user, pricing, thresholds,
                                 args.pass_env, args.case)  # fmt: skip
        if args.sign_key:
            qualify.sign(out / "report.json", args.sign_key)
        reports.append(report)
        print(qualify.markdown(report))
        print(f"forge: report written to {out}/report.json", file=sys.stderr)
    return 0 if all(r.qualified for r in reports) else 1


def _list(args: argparse.Namespace) -> int:
    rows = registry.agents(args.registry)
    if args.json:
        print(json.dumps([r.model_dump(mode="json") for r in rows], indent=2))
        return 0
    print("| Agent | Version | Status | Tier | Expires | Suite | Results |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        q = r.qualification
        results = ", ".join(f"{k} {v}" for k, v in q.rates.items()) if q else "—"
        version = r.identity.version if r.identity else "—"
        suite_name = q.suite if q else "—"
        print(f"| {r.agent} | {version} | {r.status} | {r.tier or '—'} | {r.expires or '—'} | "
              f"{suite_name} | {results} |")  # fmt: skip
    return 0


def _show(args: argparse.Namespace) -> int:
    history = registry.entries(args.registry, args.name)
    if not history:
        raise RegistryError(f"{args.name} isn't registered")
    track = registry.track(args.registry, args.name)
    if args.json:
        print(json.dumps({"status": registry.fold(history).model_dump(mode="json"),
                          "entries": [e.model_dump(mode="json") for e in history],
                          "track": track}, indent=2))  # fmt: skip
        return 0
    current = registry.fold(history)
    print(f"## {current.agent}: {current.status}"
          + (f", tier {current.tier}" if current.tier else "")
          + (f", expires {current.expires}" if current.expires else ""))  # fmt: skip
    print("\n| # | Date | Entry | By | Status | Evidence | Reason |\n|---|---|---|---|---|---|---|")
    for e in history:
        q = e.qualification
        evidence = (f"{q.suite}: " + ", ".join(f"{k} {v}" for k, v in q.rates.items())
                    + f" · `{q.fingerprint[:12]}`") if q else "—"  # fmt: skip
        print(f"| {e.seq} | {e.date} | {e.kind} | {e.by} | {e.decision.status} | {evidence} | "
              f"{e.decision.reason} |")  # fmt: skip
    if track:
        print(f"\nTrack record: {len(track)} merged PR(s): {_gate_counts(track)}")
    return 0


def _gate_counts(track: list[Any]) -> str:
    """Gate counts like "1 pass, 0 review, 1 block", plus the lines that recorded none of
    them (written from a file that wasn't a scorecard), so they add up to the merged PRs."""
    gates = [t.get("gate") if isinstance(t, dict) else None for t in track]
    counts = {g: gates.count(g) for g in ("pass", "review", "block")}
    parts = [f"{v} {k}" for k, v in counts.items()]
    if other := len(gates) - sum(counts.values()):
        parts.append(f"{other} with no gate recorded")
    return ", ".join(parts)


def compare_markdown(root: Path, names: list[str]) -> str:
    """Agents side by side on their latest qualification and track record."""
    lines = ["| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    statuses = [registry.status(root, n) for n in names]

    def row(label: str, values: list[str]) -> None:
        lines.append(f"| {label} | " + " | ".join(values) + " |")

    def q(s: registry.AgentStatus | None) -> registry.Qualification | None:
        return s.qualification if s else None

    row("Status", [s.status if s else "unregistered" for s in statuses])
    row("Version", [s.identity.version if s and s.identity else "—" for s in statuses])
    row("Suite", [x.suite if (x := q(s)) else "—" for s in statuses])
    for set_name in ("regression", "improvement", "noop"):
        row(set_name.capitalize(), [x.rates.get(set_name, "—") if (x := q(s)) else "—"
                                    for s in statuses])  # fmt: skip
    row("Tokens", [f"{x.total_tokens:,}" if (x := q(s)) else "—" for s in statuses])
    row("Cost per solved case", [
        f"${c:,.4f}" if (x := q(s)) and (c := x.cost_per_solved_case_usd) is not None
        else "not priced" for s in statuses])  # fmt: skip
    row("Time", [f"{x.total_seconds:,.0f} s" if (x := q(s)) else "—" for s in statuses])
    tracks = [registry.track(root, n) for n in names]
    row("Merged PRs", [str(len(t)) for t in tracks])
    row("Blocked at gate", [str(sum(1 for x in t if x.get("gate") == "block")) for t in tracks])
    same_suite = {x.suite_fingerprint for s in statuses if (x := q(s))}
    note = "" if len(same_suite) <= 1 else "\n\nThese agents qualified on different suites."
    return "\n".join(lines) + note + agent_compare.registry_section(root, names)


def _registry(args: argparse.Namespace) -> int:
    if args.registry_command == "init":
        for path in registry.init(args.registry, args.name):
            print(path)
        return 0
    problems = registry.verify(args.registry, args.base, args.head)
    for problem in problems:
        print(f"forge: {problem}", file=sys.stderr)
    print("forge: registry is sound" if not problems else f"forge: {len(problems)} problem(s)",
          file=sys.stderr)  # fmt: skip
    return 1 if problems else 0


def _suite(args: argparse.Namespace) -> int:
    if args.suite_command == "show":
        s = suite.load(args.path)
        print(f"{s.name}.v{s.version} · fingerprint {s.fingerprint}")
        for c in s.cases:
            print(f"- {c.id} ({c.set}) {c.provenance.label} {c.provenance.source}".rstrip())
        return 0
    problems = suite.verify_locked(args.repo, args.base, args.head)
    for problem in problems:
        print(f"forge: {problem}; add a new suite version instead", file=sys.stderr)
    return 1 if problems else 0
