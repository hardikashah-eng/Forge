"""``forge doctor``: check how a repository has set Forge up, and say how to fix each gap.

Read-only and never gated. Everything is read from one trusted revision (the default
branch by default), because that is where the gate, its workflows and its policy run
from. The only network call is an optional read of the branch's required checks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from forge import codeowners, doctor_github, gitutil, globs, policy
from forge.github import STATUS_CONTEXT

Status = Literal["ok", "info", "warn", "fail", "skip"]
POLICY_PATH = ".forge/policy.yaml"
WORKFLOWS = ".github/workflows"
CODEOWNERS_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
OTHER_CI = (".gitlab-ci.yml", "bitbucket-pipelines.yml")
_ICON = {"ok": "ok", "info": "info", "warn": "WARN", "fail": "FAIL", "skip": "skip"}
_SHA = re.compile(r"@[0-9a-f]{40}\Z")
_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^\s'\"#]+)")
_FORGE_RUN = re.compile(r"\bforge\s+(?:score|post)\b")
_FORGE_ACTION = re.compile(r"(?:^|/)forge(?:@|/|\Z)", re.IGNORECASE)
# Forge Lite: `forge score --lite`, or a caller of Forge's reusable lite.yml (`forge init`).
_FORGE_LITE = re.compile(
    r"\bforge\s+score\s+--lite\b|/forge/\.github/workflows/lite\.yml@", re.IGNORECASE
)
_SARIF_ARG = re.compile(r"--sarif\b|\bFORGE_SARIF\b")


@dataclass(frozen=True)
class Check:
    """One finding: what was checked, how it stands, and the concrete fix."""

    id: str
    status: Status
    message: str
    fix: str = ""
    path: str = ""


@dataclass(frozen=True)
class Workflow:
    path: str
    text: str
    data: dict[Any, Any]

    @property
    def name(self) -> str:
        return str(self.data.get("name") or self.path)

    @property
    def triggers(self) -> dict[str, Any]:
        # PyYAML reads the bare key `on` as the boolean True.
        raw = self.data.get("on", self.data.get(True))
        if isinstance(raw, str):
            return {raw: None}
        if isinstance(raw, list):
            return {str(t): None for t in raw}
        return dict(raw) if isinstance(raw, dict) else {}

    @property
    def jobs(self) -> dict[str, dict[str, Any]]:
        jobs = self.data.get("jobs")
        return {str(k): v for k, v in jobs.items() if isinstance(v, dict)} if jobs else {}

    def steps(self) -> Iterator[tuple[str, dict[str, Any]]]:
        for job_id, job in self.jobs.items():
            for step in job.get("steps") or []:
                if isinstance(step, dict):
                    yield job_id, step


@dataclass
class Setup:
    """What the checks read: files at one revision, plus the repository on the code host."""

    repo: Path
    rev: str
    branch: str
    workflows: list[Workflow] = field(default_factory=list)
    repository: str | None = None
    token: str | None = None

    def read(self, path: str) -> str | None:
        if not gitutil.exists_at(self.repo, self.rev, path):
            return None
        return gitutil.run_git(self.repo, "show", f"{self.rev}:{path}")


def default_rev(repo: Path) -> tuple[str, str]:
    """The default branch as (revision, branch name): origin/HEAD, else the checkout."""
    try:
        rev = gitutil.run_git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
        return rev, rev.split("/", 1)[-1]
    except gitutil.GitError:
        branch = gitutil.run_git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
        return "HEAD", branch


def load_workflows(setup: Setup) -> list[Workflow]:
    """Every workflow file at the revision that parses as a YAML mapping."""
    try:
        names = gitutil.run_git(setup.repo, "ls-tree", "--name-only", f"{setup.rev}:{WORKFLOWS}")
    except gitutil.GitError:
        return []
    found = []
    for name in sorted(names.split()):
        if not name.endswith((".yml", ".yaml")):
            continue
        path = f"{WORKFLOWS}/{name}"
        text = setup.read(path) or ""
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError:
            continue
        if isinstance(data, dict):
            found.append(Workflow(path, text, data))
    return found


def is_gate(workflow: Workflow) -> bool:
    """A workflow that scores or posts with Forge, or uses Forge's action (not Forge Lite)."""
    if _FORGE_LITE.search(workflow.text):
        return False
    if _FORGE_RUN.search(workflow.text):
        return True
    return any(_FORGE_ACTION.search(str(s.get("uses", ""))) for _, s in workflow.steps())


# --- policy --------------------------------------------------------------------------


def check_policy(setup: Setup) -> list[Check]:
    raw = setup.read(POLICY_PATH)
    if raw is None:
        return [Check("policy", "warn", f"no {POLICY_PATH} on {setup.branch}; built-in "
                      "defaults apply (test evidence isn't required)",
                      f"Add {POLICY_PATH} on {setup.branch}, starting from Forge's own, and "
                      "protect it with CODEOWNERS.", POLICY_PATH)]  # fmt: skip
    try:
        loaded = policy.Policy.model_validate(yaml.safe_load(raw) or {})
    except (ValueError, yaml.YAMLError) as exc:
        first = str(exc).splitlines()[0]
        return [Check("policy", "fail", f"{POLICY_PATH} doesn't load: {first}",
                      "Fix the file; the gate errors on every PR until it loads.",
                      POLICY_PATH)]  # fmt: skip
    found = [Check("policy", "ok", f"{POLICY_PATH} loads from {setup.branch}", path=POLICY_PATH)]
    if loaded.gate.mode == "shadow":
        found.append(Check("policy.mode", "info", "gate.mode is shadow: verdicts are posted "
                           "but never hold a PR",
                           "Set gate.mode: enforce once the shadow verdicts look right.",
                           POLICY_PATH))  # fmt: skip
    return found


# --- gate workflows ------------------------------------------------------------------


def is_lite(workflow: Workflow) -> bool:
    """Forge Lite: a day-one check on pull_request, not the trusted gate."""
    return bool(_FORGE_LITE.search(workflow.text))


def check_gate_present(setup: Setup) -> list[Check]:
    gates = [w for w in setup.workflows if is_gate(w)]
    lite = [w for w in setup.workflows if is_lite(w)]
    if lite and not gates:
        return [Check("gate.workflow", "warn", f"Forge Lite runs in {lite[0].path}: it posts "
                      "scorecards but runs on pull_request, so a PR can switch it off, and it "
                      "runs no tests",
                      "To enforce, add forge-request.yml and forge-gate.yml (docs/lite.md).",
                      lite[0].path)]  # fmt: skip
    if gates:
        names = ", ".join(w.path for w in gates)
        return [Check("gate.workflow", "ok", f"gate workflow found: {names}")]
    other = [p for p in OTHER_CI if _FORGE_RUN.search(setup.read(p) or "")]
    if other:
        return [Check("gate.workflow", "info", f"the gate runs in {', '.join(other)}; the "
                      "workflow checks below read GitHub Actions only", path=other[0])]  # fmt: skip
    return [Check("gate.workflow", "fail", f"no workflow on {setup.branch} runs `forge score` "
                  "or `forge post`",
                  "Copy forge-request.yml and forge-gate.yml from Forge's .github/workflows.",
                  WORKFLOWS)]  # fmt: skip


def check_trigger(setup: Setup, workflow: Workflow) -> list[Check]:
    on = workflow.triggers
    if "pull_request" in on:
        return [Check("gate.trigger", "fail", f"{workflow.name} runs on pull_request, from "
                      "the PR's own branch, so a PR can edit the gate that judges it",
                      "Trigger the gate with workflow_run from a pull_request workflow that "
                      "has no permissions (forge-request.yml + forge-gate.yml).",
                      workflow.path)]  # fmt: skip
    if "pull_request_target" in on:
        return [Check("gate.trigger", "warn", f"{workflow.name} runs on pull_request_target, "
                      "which GitHub turns off by default on public repositories",
                      "Switch to workflow_run, as forge-gate.yml does.",
                      workflow.path)]  # fmt: skip
    if "workflow_run" not in on:
        return [Check("gate.trigger", "info", f"{workflow.name} doesn't run on pull requests "
                      f"({', '.join(on) or 'no trigger'})", path=workflow.path)]  # fmt: skip
    return _check_upstream(setup, workflow, on["workflow_run"])


def _check_upstream(setup: Setup, workflow: Workflow, spec: Any) -> list[Check]:
    wanted = spec.get("workflows", []) if isinstance(spec, dict) else []
    names = {w.name for w in setup.workflows}
    missing = [w for w in wanted if w not in names]
    if missing:
        return [Check("gate.trigger", "fail", f"{workflow.name} waits for {missing}, which no "
                      f"workflow on {setup.branch} is named, so the gate never runs",
                      "Name the request workflow exactly as workflow_run lists it.",
                      workflow.path)]  # fmt: skip
    return [Check("gate.trigger", "ok", f"{workflow.name} runs from {setup.branch} via "
                  "workflow_run", path=workflow.path)]  # fmt: skip


def _unpinned(workflow: Workflow) -> list[str]:
    found = []
    for number, line in enumerate(workflow.text.splitlines(), start=1):
        match = _USES.match(line)
        if not match:
            continue
        ref = match.group(1)
        if ref.startswith("./") or (ref.startswith("docker://") and "@sha256:" in ref):
            continue
        if not _SHA.search(ref):
            found.append(f"line {number}: {ref}")
    return found


def check_pins(workflow: Workflow) -> list[Check]:
    loose = _unpinned(workflow)
    if not loose:
        return [Check("gate.pins", "ok", f"{workflow.name}: every action is pinned to a commit",
                      path=workflow.path)]  # fmt: skip
    return [Check("gate.pins", "warn", f"{workflow.name}: {len(loose)} action(s) not pinned "
                  f"to a commit SHA ({'; '.join(loose)})",
                  "Pin each to the full commit SHA and keep the tag as a comment, e.g. "
                  "`uses: actions/checkout@<40-hex sha> # v4`.", workflow.path)]  # fmt: skip


def _writes(perms: Any) -> list[str]:
    if perms == "write-all":
        return ["write-all"]
    if isinstance(perms, dict):
        return sorted(f"{k}: write" for k, v in perms.items() if v == "write")
    return []


def check_permissions(workflow: Workflow) -> list[Check]:
    if "permissions" not in workflow.data:
        return [Check("gate.permissions", "fail", f"{workflow.name} sets no workflow-wide "
                      "permissions, so every job gets the repository's default token",
                      "Add `permissions: {}` at the top and grant each job only what it "
                      "needs.", workflow.path)]  # fmt: skip
    found = []
    top = _writes(workflow.data["permissions"])
    if top:
        found.append(Check("gate.permissions", "warn", f"{workflow.name} grants "
                           f"{', '.join(top)} to every job",
                           "Set `permissions: {}` at the top and move each write to the one "
                           "job that needs it (forge post: pull-requests and statuses).",
                           workflow.path))  # fmt: skip
    found += _job_permissions(workflow)
    return found or [Check("gate.permissions", "ok", f"{workflow.name}: no workflow-wide "
                           "writes; each job asks for its own", path=workflow.path)]  # fmt: skip


def _job_permissions(workflow: Workflow) -> list[Check]:
    found = []
    for job_id, job in workflow.jobs.items():
        writes = _writes(job.get("permissions"))
        if "contents: write" in writes or "write-all" in writes:
            found.append(Check("gate.permissions", "warn", f"{workflow.name}: job {job_id} can "
                               "push to the repository; the gate never needs to",
                               "Use `contents: read`.", workflow.path))  # fmt: skip
        if "id-token: write" in writes:
            found.append(Check("gate.permissions", "info", f"{workflow.name}: job {job_id} can "
                               "mint OIDC tokens",
                               "Keep id-token: write only on a job that never runs the PR's "
                               "code.", workflow.path))  # fmt: skip
    if "id-token: write" in _writes(workflow.data.get("permissions")):
        found.append(Check("gate.permissions", "warn", f"{workflow.name}: every job can mint "
                           "OIDC tokens, including any that run the PR's code",
                           "Move id-token: write to the one job that needs it.",
                           workflow.path))  # fmt: skip
    return found


def _keeps_token(step: dict[str, Any]) -> bool:
    if not str(step.get("uses", "")).startswith("actions/checkout@"):
        return False
    persist = (step.get("with") or {}).get("persist-credentials", True)
    return str(persist).lower() != "false"


def check_checkouts(workflow: Workflow) -> list[Check]:
    jobs = sorted({job for job, step in workflow.steps() if _keeps_token(step)})
    if not jobs:
        return []
    return [Check("gate.checkout", "warn", f"{workflow.name}: checkout keeps the token on "
                  f"disk in job(s) {', '.join(jobs)}",
                  "Add `persist-credentials: false` to each actions/checkout step.",
                  workflow.path)]  # fmt: skip


# --- trusted scanners ----------------------------------------------------------------


def check_sarif(setup: Setup) -> list[Check]:
    gates = [w for w in setup.workflows if is_gate(w)]
    texts = [w.text for w in gates] + [setup.read(p) or "" for p in OTHER_CI]
    if any(_SARIF_ARG.search(t) and _FORGE_RUN.search(t) for t in texts):
        return [Check("scanners.sarif", "ok", "the gate passes scanner SARIF to forge score")]
    producers = [w.path for w in setup.workflows if w not in gates and "sarif" in w.text.lower()]
    fix = ("Run a pinned scanner (Semgrep, osv-scanner, CodeQL) on the PR's code in a job "
           "the gate controls, and pass its report with `forge score --sarif`. See "
           "docs/evidence.md.")  # fmt: skip
    if producers:
        return [Check("scanners.sarif", "warn", "SARIF is produced by "
                      f"{', '.join(producers)}, but the gate doesn't read it, so Security "
                      "is not measured", fix)]  # fmt: skip
    return [Check("scanners.sarif", "warn", "no workflow produces SARIF, so the Security "
                  "dimension is not measured", fix)]  # fmt: skip


# --- ownership and required checks ---------------------------------------------------


def check_codeowners(setup: Setup) -> list[Check]:
    text = next((t for p in CODEOWNERS_PATHS if (t := setup.read(p)) is not None), None)
    protect = [w.path for w in setup.workflows if is_gate(w)] + [POLICY_PATH]
    if text is None:
        return [Check("codeowners", "warn", f"no CODEOWNERS on {setup.branch}",
                      "Add .github/CODEOWNERS owning /.github/ and /.forge/, and turn on "
                      "\"Require review from Code Owners\".")]  # fmt: skip
    owned = codeowners.globs(text)
    loose = [p for p in protect if not globs.match_any(p, owned)]
    if loose:
        return [Check("codeowners", "warn", f"CODEOWNERS doesn't cover {', '.join(loose)}",
                      "Add owners for /.github/ and /.forge/.")]  # fmt: skip
    return [Check("codeowners", "ok", "CODEOWNERS covers the gate workflows and the policy")]


def check_required(setup: Setup) -> list[Check]:
    fix = (f"Make `{STATUS_CONTEXT}` a required status check on {setup.branch} "
           "(branch protection or a ruleset).")  # fmt: skip
    if not (setup.repository and setup.token):
        return [Check("required.check", "skip", "pass --repository and set "
                      "FORGE_GITHUB_TOKEN to read the required checks", fix)]  # fmt: skip
    contexts, error = doctor_github.required_contexts(setup.token, setup.repository,
                                                      setup.branch)  # fmt: skip
    if error:
        return [Check("required.check", "skip", f"couldn't read the required checks: {error}",
                      fix)]  # fmt: skip
    if STATUS_CONTEXT in contexts:
        return [Check("required.check", "ok", f"`{STATUS_CONTEXT}` is required on "
                      f"{setup.branch}")]  # fmt: skip
    return [Check("required.check", "fail", f"`{STATUS_CONTEXT}` isn't a required check on "
                  f"{setup.branch}, so a blocked PR can still merge", fix)]  # fmt: skip


# --- running and reporting -----------------------------------------------------------

PER_WORKFLOW: tuple[Callable[[Workflow], list[Check]], ...] = (
    check_pins,
    check_permissions,
    check_checkouts,
)


def run(setup: Setup) -> list[Check]:
    """Every check, in a fixed order."""
    setup.workflows = load_workflows(setup)
    found = check_policy(setup) + check_gate_present(setup)
    for workflow in (w for w in setup.workflows if is_gate(w)):
        found += check_trigger(setup, workflow)
        for check in PER_WORKFLOW:
            found += check(workflow)
    return found + check_sarif(setup) + check_codeowners(setup) + check_required(setup)


def summary(checks: list[Check]) -> dict[str, int]:
    counts = {status: 0 for status in _ICON}
    for check in checks:
        counts[check.status] += 1
    return counts


def markdown(checks: list[Check], setup: Setup) -> str:
    lines = [f"# Forge doctor: {setup.branch} ({setup.rev})", ""]
    for check in checks:
        lines.append(f"- **{_ICON[check.status]}** `{check.id}` {check.message}")
        if check.fix and check.status not in ("ok",):
            lines.append(f"  - Fix: {check.fix}")
    counts = summary(checks)
    lines += ["", ", ".join(f"{n} {s}" for s, n in counts.items() if n), ""]
    return "\n".join(lines)


def to_json(checks: list[Check], setup: Setup) -> str:
    body = {"branch": setup.branch, "rev": setup.rev, "summary": summary(checks),
            "checks": [asdict(c) for c in checks]}  # fmt: skip
    return json.dumps(body, indent=2) + "\n"
