# Trust model, anti-gaming and validation

Forge is a governance tool, so it has to be harder to fool than the agents it judges. This page lists what Forge guarantees today, what it doesn't yet, and how the scoring model will be validated against real outcomes.

Status key: ✅ in place · 🟡 partly in place · ⬜ planned (the [roadmap](roadmap.md) says when).

---

## A. A trustworthy enforcement engine

| Requirement | Status | How |
|---|---|---|
| Unscored code is never a silent pass | ✅ | Changed code in a language without a runner, or without standards, is listed as **incomplete evidence**. Gate: `on_unscored_language` (default **review**). |
| Tool-version mismatch can't pass | ✅ | Each tool's version is compared with the standards pin. A mismatch makes the result incomplete. Gate: `on_toolchain_mismatch` (default **block**). |
| A check that can't run fails closed | ✅ | Gate: `on_check_error` (default **block**). |
| Isolation from untrusted PR contents | 🟡 | Forge only does static analysis on the PR. The PR tree is exported byte for byte from git's objects, not with `git archive`, whose `export-ignore` and `export-subst` rules come from the PR's own `.gitattributes`; a symlink that leads out of the tree is exported as a plain file holding its target text, never as a link. Tools run as `python -E -P -m <tool>`, with a minimal environment and Forge's own config only (`ruff --isolated`, an empty mypy config, so no plugins). A PR that ships its own `mypy/` or `ruff/` package can't replace the tool, and a test proves it. A PR's **tests** run in the gate's separate tests job, which hands its evidence to the scoring job as data: as an unprivileged user, in a private network namespace with no network (setup reaches only package indexes through an allowlisting proxy), with an allowlisted environment that drops secret-looking names, no inherited descriptors and a private `TMPDIR` ([sandbox-network.md](sandbox-network.md)). ⬜ The same isolation for `forge mutate` and agent qualification; containers or microVMs for file-system isolation. |
| Policy from the latest trusted target branch | ✅ | Standards and `.forge/policy.yaml` are read from `--policy-ref`. This defaults to the target branch tip as given (`origin/main`), not the merge base. Findings are still compared against the merge base, so only what the PR adds is charged. A test covers a policy tightened on `main` after the PR branched. |
| Agents can't edit the gate to approve themselves | 🟡 | `forge-gate.yml` runs on `workflow_run`, so the workflow file, the Forge code and the policy all come from the default branch, and the PR head is fetched as data only. (GitHub now blocks `pull_request_target` on public repos by default, which made every earlier gate run end in `startup_failure`.) Scoring runs with a read-only token. A separate reporting job, which never touches PR code, sets the **Forge compliance gate** commit status. If a PR removes the request workflow, the status never appears and the PR can't merge. Residual risk: a same-repo branch could add its own workflow that posts a status with the same name. CODEOWNERS review of `.github/` closes this. CODEOWNERS covers `.github/`, `.forge/`, `standards/`, `src/forge/`. ⬜ Turn on branch protection: make **Forge compliance gate** a required check and require code-owner review. That's a repo setting, not code. |
| Reproducible verdicts | ✅ | Tools are pinned. Every verdict carries a SHA-256 fingerprint over the base, head and policy revisions, the policy, the standards hashes, the tool versions and all findings. Identical inputs give identical fingerprints, checked by tests and by `forge baseline`. |

## B. Calibrated scoring: cosmetic vs incomplete evidence vs real risk

Every finding has a **tier**, set per language in the standards (`tiers:`, longest code prefix wins):

| Tier | Python examples | Effect |
|---|---|---|
| **Defect** | type errors, `B` (bugbear), `S` (security), `F` (pyflakes errors), syntax errors, test integrity, `error`/`block` rules | Full penalty, never capped. These drive the gate. |
| **Hygiene** | unused imports and variables, noisy security heuristics (`S603`, `S607`), `zip()` without `strict=` (`B905`), missing type annotations in tests, `warning`/`info` rules | Capped at **15 points** per language. |
| **Cosmetic** | formatting, line length, import order, pyupgrade | Capped at **5 points** per language. |
| **Evidence** | `import-not-found`, `import-untyped` (dependency missing from the scoring environment) | No points. Listed as incomplete evidence; gate `on_dependency_gap` (default pass). |

Two more rules keep one decision from being counted dozens of times:

- **Repeats:** the first 3 findings of the same code (or rule) cost full points; each later one costs 1 point. All of them are still listed.
- **Test integrity** findings (removed 20, skipped 20, weakened 10) are capped at **40 points**, but any one of them still sends the PR to review.

Hygiene and cosmetic together can cost at most 20 points. Style noise alone can therefore never push a PR below the review threshold of 80, while a single type error still can. Asserts in test files are allowed by default.

The PR comment lists defects in full and folds hygiene and cosmetic findings into a collapsed section.

## C. Anti-gaming

Agents will optimize for whatever they are scored on. Each known shortcut needs a capability that closes it:

| Shortcut | Capability | Status |
|---|---|---|
| Deleting failing tests | Test integrity: tests removed compared with the base (moves are matched by name) | ✅ Python, Go, Rust, TypeScript, C++ |
| Skipping tests | Test integrity: `skip`/`xfail`, `t.Skip`, `#[ignore]`, `.skip`/`.todo`, `DISABLED_`, `GTEST_SKIP` added | ✅ all five |
| Weakening assertions | Test integrity: fewer assertions in a test, or an assertion that can never fail | ✅ all five |
| Switching tests off without touching them | Test bypass: CI test steps removed or ignoring failure, test filters, runner exclusions, Go build tags on tests, lower coverage thresholds; blocked unless declared with `Forge-Test-Change:` | ✅ |
| Adding meaningless tests | New tests that assert nothing are flagged; mutation testing on the changed lines (`forge mutate`) lists surviving mutants and new tests that kill none, shown but not gated ([mutation-testing.md](mutation-testing.md)) | 🟡 Python; not yet in the gate's sandbox job |
| Running PR code inside the scorer | Static checks only by default; Rust's clippy (build scripts, proc-macros) runs only with `--allow-exec` in a sandbox job, otherwise reported as needing the sandbox | ✅ |
| Splitting a risky change into small PRs | Change-set aggregation by ticket, agent session or branch, plus cumulative risk per ticket | ⬜ Days 76–90 |
| Unnecessary abstraction or fluff | Scope and reusability analysis on the syntax tree (incidental lines, dead additions, clones) | ⬜ Days 31–45 |
| Editing the scoring rules | Policy and standards read from the target branch; CODEOWNERS on `.forge/` | ✅ |
| Claiming tests passed without running them | Test results come only from the gate's own test job (`forge tests run`), defined on the default branch, never from the PR's CI or the agent | ✅ |
| Weakening a test, or adding a runner hook, so a broken change passes | The test job runs the PR's code with the **target branch's** test files and runner config; PR-only runner config (`conftest.py`, `jest.config.*`, …) is left out | ✅ |
| Tampering with the results from inside the test run | Everything runs as an unprivileged sandbox user with an empty environment; all its processes are killed before Forge reads the report, and the evidence is written where that user can't write | ✅ |
| Sending the gate's token or the PR's findings out from the test run | No token or secret-looking variable reaches the sandbox, and the tests run with no network at all (setup: package indexes only); the evidence records the isolation, and a run without it is refused or untrusted ([sandbox-network.md](sandbox-network.md)) | ✅ tests job · 🟡 a live red-team PR on GitHub's runners is still to run |
| Product code that detects the test harness and behaves differently | Not detectable by running tests: the code runs inside the test process. Reviewers see it in the diff | ⚠️ residual risk |
| Skipping required checks | Fail closed: a check that can't run, an unpinned tool or unscored code blocks or goes to review | ✅ |
| Editing the gate workflow | `workflow_run`: the gate always runs from the default branch | ✅ (plus branch protection, a setting) |

### Trusted test evidence

```text
find  ─▶ tests (sandbox user, contents:read) ─▶ score (read-only, never runs PR code) ─▶ report (status + comment)
```

`forge tests run` runs at the merge base and at the head, so only failures the PR introduces are charged:

| Finding | Points | Gate |
|---|---|---|
| A test fails at the head but passes, or doesn't exist, at the base | 25 | Block (`on_test_failure`) |
| The target branch's version of a test the PR **edited** fails (the PR changed the expectation) | 20 | Review (`on_test_integrity`) |
| …and the PR **weakened** that test (fewer, trivial or skipped assertions) | 25 | Block: a weaker test is hiding a broken change |
| A test that ran at the base didn't run at the head | 20 | Review (`on_test_integrity`) |
| The tests couldn't run, or produced no results | — | Block (`on_check_error`) |
| The tests ran without the sandbox user, e.g. a local `run_tests` from an agent | — | Review (`on_untrusted_test_evidence`) |
| The tests ran with the network open because no namespace could be made (`--network-fallback warn`) | — | Review (`on_untrusted_test_evidence`) |
| No namespace could be made and the run was refused (the default with `--sandbox-user`) | — | Block (`on_check_error`) |
| No evidence when the policy requires it (`require_test_evidence`) | — | Review (`on_missing_test_evidence`) |

The evidence carries a fingerprint over its contents. The fingerprint catches accidental edits, but it isn't a signature: what makes the evidence trustworthy is that only the gate's own job, defined on the default branch, produces it.

## D. Validating the risk model

The weights in [scoring.md](scoring.md) are assumptions until history backs them up. The goal is to show that a low score really predicts more problems than a high one, and does so better than trivial baselines.

**Labels.** For each historical merged PR, the outcome is whether it was later reverted, needed a follow-up fix within 30 days (SZZ on bug-fix commits), or was linked to an incident or bug issue.

**Method.**

1. Replay at least 1,000 merged PRs from the user's repos and 3–5 public projects with long PR and defect history. `forge baseline` does the replay and checks that every PR's fingerprint is identical across runs.
2. Compare Forge's score with simple baselines: lines changed, files changed and file churn. Forge has to beat them on AUC and on precision at the top 10% riskiest PRs.
3. Check monotonicity: the defect rate in each score decile should rise as the score falls. A score of 20 has to be measurably riskier than 80.
4. Fit weights on part of the history, test them on later PRs (split by time, never at random), and freeze the result into a scorer version.

**Success criteria (initial).**

- 100% reproducibility for identical, fully pinned inputs.
- At least 1,000 historical PRs evaluated.
- Better than PR size and file churn at predicting reverts and follow-up fixes.
- Policy violations and test tampering detected consistently.
- Less unnecessary human review with no increase in missed defects.

**Accepted PRs as a sanity check.** PRs that well-run projects merged are mostly fine. If Forge sends many of them to review, it is miscalibrated: each such PR is read, and the rule or tier responsible is adjusted. The first baseline is in [baseline/](baseline/).

## Human approval of REVIEW

A REVIEW verdict is a request for a person, so it must not turn the required status green by
itself. The gate sets **Forge compliance gate** to *pending* with the text
`Forge: REVIEW (verdict <first 12 characters of the fingerprint>)`. It turns *success* only
when `forge approve` (run by `forge-approval.yml`, from the default branch, after any review
is submitted or dismissed) finds enough approvals that meet `.forge/policy.yaml`:

```yaml
gate:
  review_approval:
    required: true        # false: REVIEW passes the status as before
    min_approvals: 1
    bind: commit          # or "verdict": the approval must contain Forge-Approve: <fp12>
    approvers: []         # empty: anyone with write access (OWNER, MEMBER, COLLABORATOR)
    status_creators: ["github-actions[bot]"]  # who sets the gate's status (add an App's login)
  require_risk_profile: false  # true: no reviewed risk profile sends Risk to review
```

- Only approvals of the PR's current head commit count, so any new push needs a new
  approval. The PR author and bots never count, and a later "changes requested" from a
  permitted reviewer cancels approvals.
- `forge approve` only acts on a REVIEW status set by a creator in `status_creators`
  (GitHub Actions by default, from the trusted policy only); it never turns a BLOCK, a PASS,
  or a status someone else wrote into success. See
  [review-status-creators.md](review-status-creators.md) before adding a GitHub App.
- With `bind: verdict`, an approval names the verdict it approves. If the target branch moves
  and the verdict changes, the old approval no longer counts.
- Approvals still need the gate to be a required status check in branch protection; Forge
  can't set that for you.

## Agent registry fails closed

When `FORGE_REGISTRY_REPO` is set, the score job always writes `out/agent.json`: allowed for
a person with no declared agent, otherwise the registry's answer. If the registry can't be
cloned, fails `forge registry verify`, or the check errors, the file records a block. The
report job passes `--registry-required`, so a missing or unreadable file blocks too. An
onboarded agent's `risk_budget` is compared with the PR's Risk score, and a PR above it is
blocked.

## Risk without a reviewed profile

Without `.forge/risk-profile.yaml`, every unit gets the spec's default criticality (0.2), so
Risk can't exceed 20, below the review threshold of 40. Risk now lists this under
"incomplete" on every scorecard. Set `gate.require_risk_profile: true` to send such PRs to
review until a profile has been reviewed and merged.
