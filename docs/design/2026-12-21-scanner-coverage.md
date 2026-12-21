# Scanner coverage gaps

Status: **built**, December 21, 2026. Security evidence, roadmap step 5 ("Security evidence"). Nothing here changes a locked spec: the result is shown on the scorecard and is never scored, gated or part of the fingerprint.

User docs: [../scanner-coverage.md](../scanner-coverage.md).

## Problem

The Security dimension counts SARIF findings on the lines a PR added. Silence from a scanner reads the same whether the scanner looked and found nothing or never looked: a repo with Bandit as its only scanner gives a PR that adds a Go service a clean Security result. Today a reviewer has to know which scanners run and what each covers to notice that.

Forge's own repo shows the gap: [`security.yml`](../../.github/workflows/security.yml) runs gitleaks, pip-audit and dependency review, so secrets and dependencies are covered, but nothing analyses the Python source.

## Goal

For each language and file kind a PR changes, say which trusted scanner report covers it, which scanner is only set up in CI, and which kinds have nothing, so a reviewer reads a clean Security score for what it is.

## Goals and non-goals

Goals:

- A per-PR list of file kinds with a status: scanned, set up in CI with no report, or gap.
- Coverage from the same trusted SARIF reports the Security dimension reads, and from CI files at the trusted revision.
- Deterministic for the same revisions and report files; no network; no new dependency.
- A standalone command and an opt-in scorecard section.

Non-goals:

- Gating, or changing any score or the fingerprint. The December 20 proof replay found none of the eight scores beat flagging the largest PRs, and the draft policy keeps only Compliance and Security gating ([demotion.md](../demotion.md)); a new gate needs its own proof.
- Knowing which rules a scanner had turned on.
- Running scanners or checking that a report scanned the PR's exact revision (the Security dimension's trust rules cover that).
- Changing the Security spec or `sarif.py`.

## Design

1. **File kinds.** `area_of(path)` maps a changed file to a kind: a language by extension, `terraform`, `dockerfile`, `dependencies` (manifests and lock files), `github-actions` (workflow files), or nothing. Vendored and build directories are skipped. Every changed file also counts for `secrets`.
2. **Reports.** Each run in each `--sarif` report is matched by its normalised `tool.driver.name` to a table of known scanners and what each can scan. A known scanner covers its table entry only, not the kinds of files its findings name (gitleaks on a `.py` file isn't Python analysis). CodeQL is read per run from its query-pack extensions (`codeql/<lang>-queries`) and `automationDetails.id`, plus the files it reported on. An unknown tool covers the kinds of files it reported on and is listed as unrecognised; `--scanner-covers NAME=area,…` names its coverage.
3. **CI.** Files under `.github/workflows/`, `.gitlab-ci.yml`, `bitbucket-pipelines.yml` and `.circleci/config.yml` are read with `git show` at the trusted revision (`--policy-ref`, default the target branch tip) and matched against each scanner's patterns. CodeQL's languages come from lines that mention a language.
4. **Status.** Per kind: `covered` if a report's scanner covers it, else `configured` if a CI scanner does, else `uncovered`.
5. **Output.** A pydantic `Coverage` model (JSON with `--json`) and a Markdown section appended through the `score_extras` hook after the score is computed.

```mermaid
flowchart LR
  diff["git diff merge-base..head"] --> kinds["area_of: file kinds"]
  sarif["trusted --sarif reports"] --> rep["from_reports: scanner → kinds"]
  table["known scanner table"] --> rep
  extra["--scanner-covers"] --> rep
  ci["CI files at trusted ref"] --> cfg["from_ci: scanner → kinds"]
  table --> cfg
  kinds --> an["analyse: covered / configured / uncovered"]
  rep --> an
  cfg --> an
  an --> md["scorecard section (informational)"]
  an --> json["forge scanner-coverage --json"]
```

Code: `src/forge/scanner_coverage.py`, `src/forge/commands/scanner_coverage.py` (a discovered command module; no shared file edited).

## Alternatives considered

- **Coverage from the files scanners reported on.** Simple, but a scanner with no findings looks like no scanner, and secret or dependency scanners would look like they analyse every language they flag. Used only for unknown tools, where it is the only evidence.
- **A `scanners:` section in `.forge/policy.yaml`.** Explicit, but it edits the shared policy schema and asks every repo to keep a list in step with CI. CI files and reports already say most of it; `--scanner-covers` fills the rest. Can be added later.
- **Parse workflow YAML properly.** More precise for CodeQL's matrix, but scanners appear in `run:` scripts, composite actions and other CI systems; text matching handles all of them the same way and fails visibly (a note) when CodeQL's languages can't be read.
- **Show it on every scorecard that has `--sarif`.** Changes existing scorecards for every user. Opt-in (`--scanner-coverage`) instead; turning it on by default later is a one-line change.

## Testing

`tests/test_scanner_coverage.py`: file-kind mapping, including vendored paths; a known scanner's coverage not widened by its findings; unknown tools and `--scanner-covers`; Semgrep driver-name variants; CodeQL languages from a workflow matrix and the note when they can't be read; bad `--scanner-covers` refused; CI read at the base, so a PR adding a gosec workflow doesn't cover its own Go (and does once the trusted ref has it); Markdown wording; the command's JSON and exit codes; and `forge score --scanner-coverage` leaving the scorecard JSON (score, gate, fingerprint) identical.

## Risks

- **False comfort.** "Scanned" means a scanner that can analyse the kind ran, not that its rules fit. The docs say so, and the section is never a gate.
- **Stale table.** Scanner names and coverage change. The table is plain data in one place; unknown tools are shown, not hidden.
- **Text matching in CI.** A scanner mentioned in a comment counts as set up. That status is visibly weaker than "scanned".

## Trade-offs and assumptions

- **Opt-in** on `forge score` (default off): existing scorecards don't change. Reversible by default-on later.
- **Unknown CodeQL languages cover nothing** rather than all CodeQL languages: a possible false gap is safer than a hidden one, since this is shown, not gated.
- **CI read at the trusted revision**, as with `.forge/`: a PR can't claim coverage by adding a workflow.
- **Only trusted `--sarif` reports count**, not `--advisory`, matching what the Security dimension scores.
- **Secrets as a kind for every changed file**, since secret scanners are language-agnostic.
- **Assumed** scanner coverage comes from each tool's documented language support as of December 2026, not from running them.
- **Exit code 0** on any result: the command reports, it doesn't fail a job.

## Follow-ups

- An MCP tool (`scanner_coverage`) once the README's tool table can take a row.
- Read coverage from the policy (`scanners:` with rule packs) if repos want to say more than CI shows.
- Feed the trusted scanner job planned for `forge-gate.yml` (roadmap step 5) and turn the section on by default there.
- Count Semgrep's rule languages from `rules[].properties` where reports include them, to narrow "can scan" to "did scan".
