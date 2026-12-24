"""MCP server exposing Forge to any coding agent.

Every agent that calls these tools gets the same answer for the same revisions: the
scores depend only on the git trees, the reviewed standards and the pinned tools.

The tools are a preview of what the CI gate will say. The gate is the authority: it reads
standards and policy from the target branch, never from the PR, so passing ``policy_ref``
here can change the preview but never the gate.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from forge import (
    __version__,
    bypass,
    changeset,
    cli_agents,
    compliance,
    gitutil,
    integrity,
    mcp_tools,
    meter,
    outpath,
    qualify,
    report,
    rulecheck,
    scorecard,
    suite,
    testrun,
)
from forge import registry as agent_registry
from forge import spec as spec_mod
from forge import standards as std_mod
from forge.context import open_context
from forge.dimensions import registry
from forge.mcp_errors import ForgeServer
from forge.runners import get_runner

server: MCPServer = ForgeServer(
    "forge",
    instructions=(
        "Forge scores pull requests deterministically, the same for every agent. "
        "Before opening a PR: call check_tests (fast, no tools) to make sure you haven't "
        "removed, skipped or weakened a test or switched tests off in CI; then score_pr "
        "for the exact scorecard CI will post; then explain_score for any dimension that "
        "is low. Fix findings instead of adding fluff: the formulas are locked "
        "(get_formula shows them) and the gate reads its rules from the target branch. "
        "If you must change how tests run, say why in a 'Forge-Test-Change: <reason>' git "
        "trailer. Languages: Python, Go, Rust, TypeScript, C/C++ (list_languages). "
        "allow_exec=true lets Rust builds run build scripts and proc-macros; use it only "
        "where running this repo's code is safe."
    ),
)


def _languages() -> list[dict[str, Any]]:
    out = []
    for language in std_mod.available_languages():
        loaded = std_mod.load(language).standards
        out.append(
            {
                "language": language,
                "files": loaded.files,
                "checks": sorted(loaded.checks),
                "scored_by_forge": get_runner(language) is not None,
                "toolchain": loaded.toolchain,
                "runs_repo_code_without_allow_exec": False,
                "needs_allow_exec_for": ["typecheck", "lint"] if language == "rust" else [],
            }
        )
    return out


@server.tool()
def list_languages() -> dict[str, Any]:
    """Languages Forge scores, the checks it runs for each, the pinned tool versions,
    and which checks need ``allow_exec`` (only Rust's clippy, which runs build scripts)."""
    return {"forge_version": __version__, "languages": _languages()}


@server.tool()
def check_compliance(
    repo_path: str,
    base: str,
    head: str = "HEAD",
    policy_ref: str | None = None,
    allow_exec: bool = False,
    test_evidence_path: str | None = None,
) -> dict[str, Any]:
    """Score new lint, type, format, rule and test-integrity failures between two revisions,
    for every changed language, plus any change that switches tests off (test bypass).

    ``base`` is the target branch (its tip supplies the standards and policy unless
    ``policy_ref`` names another trusted revision). Returns the verdict (score, gate,
    findings by tier, test bypasses, checks that need a sandbox, rules Forge can't enforce,
    incomplete evidence, fingerprint) and the Markdown report.
    """
    verdict = compliance.check(
        Path(repo_path),
        base,
        head,
        policy_ref=policy_ref,
        allow_exec=allow_exec,
        test_evidence=_load_evidence(test_evidence_path),
    )
    return {"verdict": verdict.model_dump(mode="json"), "markdown": report.markdown(verdict)}


@server.tool()
def check_tests(repo_path: str, base: str, head: str = "HEAD") -> dict[str, Any]:
    """Fast, tool-free check that a change keeps the tests honest, in every language.

    Reports tests removed, newly skipped, with fewer assertions, with assertions that can
    never fail, or new tests that assert nothing; and changes that stop tests from running
    or failing (CI commands removed or made to ignore failure, test filters, runner
    exclusions, Go build tags on test files, lowered coverage thresholds). Also returns any
    ``Forge-Test-Change`` trailers that declare an intended change.
    """
    repo = Path(repo_path).resolve()
    head_sha = gitutil.resolve(repo, head)
    base_sha = gitutil.merge_base(repo, gitutil.resolve(repo, base), head_sha)
    changed = gitutil.changed_files(repo, base_sha, head_sha)
    deleted = gitutil.deleted_files(repo, base_sha, head_sha)
    with tempfile.TemporaryDirectory(prefix="forge-tests-") as tmp:
        base_tree = gitutil.export_tree(repo, base_sha, Path(tmp) / "base")
        head_tree = gitutil.export_tree(repo, head_sha, Path(tmp) / "head")
        weakened = integrity.check_tests(base_tree, head_tree, changed, deleted)
        bypassed = bypass.detect(base_tree, head_tree, changed, deleted)
    trailers = gitutil.run_git(
        repo,
        "log",
        "--format=%(trailers:key=Forge-Test-Change,valueonly,unfold,separator=%x00)%x1e",
        f"{base_sha}..{head_sha}",
    )
    declared = [v.strip() for c in trailers.split("\x1e") for v in c.split("\x00") if v.strip()]
    return {
        "base": base_sha,
        "head": head_sha,
        "test_integrity": [f.model_dump(mode="json") for f in weakened],
        "test_bypass": [f.model_dump(mode="json") for f in bypassed],
        "declared": declared,
        "ok": not weakened and not bypassed,
    }


@contextmanager
def _env_for_call(name: str, value: str | None) -> Iterator[None]:
    """Set ``name`` for one tool call, then put back what the server started with.

    The server is long-lived: a value left behind by one call would feed every later
    call, so a different repo or PR would be scored with another call's evidence.
    ``None`` leaves the variable as it is.
    """
    if value is None:
        yield
        return
    before = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = before


@server.tool()
def score_pr(
    repo_path: str,
    base: str,
    head: str = "HEAD",
    policy_ref: str | None = None,
    only: list[str] | None = None,
    allow_exec: bool = False,
    test_evidence_path: str | None = None,
    sarif_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Score every scorecard dimension for a change and apply the gates.

    ``sarif_paths``: trusted scanner reports (SARIF) for the Security dimension, for this
    call only; omitted, Security reads the server's own ``FORGE_SARIF``, if any.
    Returns the scorecard (each dimension's score, gate, signals and items, plus one
    fingerprint) and the Markdown that Forge posts on the PR. The result is the same for
    every agent that asks.
    """
    sarif = None if sarif_paths is None else os.pathsep.join(sarif_paths)
    with _env_for_call("FORGE_SARIF", sarif):
        card = scorecard.score(
            Path(repo_path),
            base,
            head,
            policy_ref=policy_ref,
            only=only,
            allow_exec=allow_exec,
            test_evidence=_load_evidence(test_evidence_path),
        )
    return {"scorecard": card.model_dump(mode="json"), "markdown": report.scorecard_markdown(card)}


@server.tool()
def explain_score(
    repo_path: str,
    dimension: str,
    base: str,
    head: str = "HEAD",
    policy_ref: str | None = None,
    include_formula: bool = False,
    allow_exec: bool = False,
    test_evidence_path: str | None = None,  # as given to score_pr, for the same Compliance
) -> dict[str, Any]:
    """Explain one dimension's score: each signal's measured value, its good and bad
    anchors, weight, normalized value and the points it moved, plus the items behind it
    and the locked spec (or the custom dimension's file) that defines the formula."""
    card = scorecard.score(
        Path(repo_path),
        base,
        head,
        policy_ref=policy_ref,
        only=[dimension],
        allow_exec=allow_exec,
        test_evidence=_load_evidence(test_evidence_path),
    )
    result = card.dimension(dimension)
    if result is None:
        return {"error": f"{dimension} is unknown or disabled; have {scorecard.available()}"}
    out: dict[str, Any] = {
        "result": result.model_dump(mode="json"),
        "markdown": report.explain_markdown(result, heading="##"),
    }
    if include_formula and result.spec_path:
        out["formula"] = scorecard.definition(Path(repo_path), card.policy_revision, result)
    return out


def _load_evidence(path: str | None) -> testrun.Evidence | None:
    return testrun.load(Path(path)) if path else None


@server.tool()
def run_tests(
    repo_path: str,
    base: str,
    head: str = "HEAD",
    out_path: str | None = None,
    languages: list[str] | None = None,
) -> dict[str, Any]:
    """Run the tests the way the gate does: the PR's code against the target branch's
    tests and test-runner config, at the merge base and at the head.

    This runs the repo's code on this machine, without the gate's sandbox user, so the
    gate treats these results as untrusted; use them to find failures early. Returns a
    summary per language and, with ``out_path`` (relative paths are taken from the
    repo), writes the evidence file that check_compliance and score_pr accept as
    ``test_evidence_path``; ``evidence_path`` is where it went, as an absolute path.
    """
    with open_context(Path(repo_path), base, head) as ctx:
        changed = {ctx.language_of(p) for p in ctx.changed + ctx.deleted}
        picked = {
            lang: ctx.standards[lang]
            for lang in sorted(x for x in changed if x is not None)
            if not languages or lang in languages
        }
        evidence = testrun.collect(
            ctx.base_tree, ctx.head_tree, picked, (ctx.compare_sha, ctx.head_sha, ctx.policy_sha)
        )
    written = outpath.resolve(repo_path, out_path) if out_path else None
    if written:
        written.write_text(evidence.model_dump_json(indent=2), encoding="utf-8")
    summary = [
        {
            "language": r.language,
            "tree": r.tree,
            "ran": r.ran,
            "error": r.error,
            "failed": sorted(t.name for t in r.results if t.outcome == "failed"),
            "passed": sum(1 for t in r.results if t.outcome == "passed"),
            "restored_from_target": r.restored,
            "ignored_pr_config": r.ignored,
        }
        for r in evidence.runs
    ]
    evidence_path = str(written) if written else None
    return {"fingerprint": evidence.fingerprint, "runs": summary, "evidence_path": evidence_path}


@server.tool()
def qualify_agent(
    agent_command: str,
    name: str,
    version: str,
    suite_path: str,
    out_path: str,
    sandbox_user: str | None = None,
    pricing_path: str | None = None,
    registry_path: str | None = None,
    cases: list[str] | None = None,
) -> dict[str, Any]:
    """Run an agent on a qualification suite (known regressions, improvements, no-ops)
    and return the sealed report: pass rates per set, every case's result, scorecard and
    effort (tokens measured by Forge's proxy, cost, time, iterations).

    This runs the agent's launch command on this machine. Onboarding still happens only
    through `forge agent onboard` and a reviewed registry PR.
    """
    agent = qualify.AgentSpec(name=name, version=version, command=agent_command)
    thresholds = (
        agent_registry.load_config(Path(registry_path)).thresholds if registry_path else None
    )
    pricing = meter.load_pricing(Path(pricing_path)) if pricing_path else None
    report = qualify.qualify(agent, suite.load(Path(suite_path)), Path(out_path), sandbox_user,
                             pricing, thresholds, None, cases)  # fmt: skip
    return {"report": report.model_dump(mode="json"), "markdown": qualify.markdown(report)}


@server.tool()
def agent_record(registry_path: str, name: str | None = None) -> dict[str, Any]:
    """An agent's registry history (identity, qualifications, decisions, track record),
    or every agent's current status when ``name`` is omitted."""
    root = Path(registry_path)
    if name is None:
        return {"agents": [a.model_dump(mode="json") for a in agent_registry.agents(root)]}
    history = agent_registry.entries(root, name)
    if not history:
        return {"error": f"{name} isn't registered"}
    return {
        "status": agent_registry.fold(history).model_dump(mode="json"),
        "entries": [e.model_dump(mode="json") for e in history],
        "track": agent_registry.track(root, name),
    }


@server.tool()
def compare_agents(registry_path: str, names: list[str]) -> dict[str, Any]:
    """Agents side by side: qualification results, tokens, cost per solved case, time,
    and their track records."""
    return {"markdown": cli_agents.compare_markdown(Path(registry_path), names)}


@server.tool()
def check_agent(registry_path: str, login: str, version: str | None = None) -> dict[str, Any]:
    """Whether PRs from this account may merge: onboarded, current and the qualified version."""
    return agent_registry.check(Path(registry_path), login, version).model_dump(mode="json")


@server.tool()
def score_change_set(members: list[dict[str, Any]], link: str) -> dict[str, Any]:
    """Score linked PRs across repos as one change: each member's scorecard plus the
    aggregate (worst gate, risk added up, partial merges blocked).

    ``members``: [{"name", "repo" (local path), "base", "head", optional "policy_ref",
    "repository" (owner/repo), "pr"}]. ``link`` names the change set.
    """
    manifest = changeset.Manifest.model_validate({"link": link, "members": members})
    result = changeset.score_changeset(manifest)
    return {"changeset": result.model_dump(mode="json"), "markdown": changeset.markdown(result)}


@server.tool()
def list_dimensions() -> dict[str, Any]:
    """Every scorecard dimension with its locked spec file, version and direction."""
    out = []
    for d in registry():
        loaded = spec_mod.load(d.spec_file, d.spec_sha256)
        out.append(
            {
                "id": d.id,
                "title": d.title,
                "spec": d.spec_file,
                "sha256": d.spec_sha256,
                "version": loaded.version,
                "direction": loaded.params.get("direction"),
            }
        )
    return {"dimensions": out}


@server.tool()
def get_formula(dimension: str) -> dict[str, Any]:
    """The locked spec for a dimension: how its 0–100 score is calculated. Verified
    against the hash pinned in Forge's code; agents can read it but never change it."""
    match = next((d for d in registry() if d.id == dimension), None)
    if match is None:
        return {"error": f"{dimension} is unknown; have {scorecard.available()}"}
    loaded = spec_mod.load(match.spec_file, match.spec_sha256)
    return {"spec": match.spec_file, "sha256": loaded.sha256, "params": loaded.params,
            "text": spec_mod.read_bytes(match.spec_file).decode("utf-8")}  # fmt: skip


@server.tool()
def verify_specs(repo_path: str, base: str, head: str = "HEAD") -> dict[str, Any]:
    """Check that a change doesn't edit or delete any locked scoring spec."""
    violations = spec_mod.verify_immutable(Path(repo_path), base, head)
    return {"ok": not violations, "violations": violations}


@server.tool()
def list_standards(language: str | None = None, repo_path: str | None = None) -> dict[str, Any]:
    """Show the checks and best-practice rules for a language (or all languages), with
    their rationale, and which rules Forge enforces automatically versus lists for review.

    With ``repo_path``, the repo's ``.forge/standards/<language>.yaml`` overrides apply.
    """
    known = std_mod.available_languages()
    if language and language not in known:
        return {"error": f"{language!r} is not a known language; have {known}"}
    languages = [language] if language else known
    out: dict[str, Any] = {}
    for lang in languages:
        loaded = std_mod.load(lang, Path(repo_path) if repo_path else None)
        data = loaded.model_dump(mode="json")
        data["rules_not_enforced"] = rulecheck.not_enforced(lang, loaded.standards)
        out[lang] = data
    return out[language] if language else {"languages": out}


mcp_tools.register_all(server)  # tools discovered in forge/mcp_tools/


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
