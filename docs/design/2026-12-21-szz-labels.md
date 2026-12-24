# SZZ labels for reverts and follow-up fixes

Status: **built** (backlog FRG-10, P0, February slice "Provenance and validation"). December 21, 2026.

Nothing here changes a score, a gate or a locked spec. It changes which merged PRs the outcome
ledger labels L3 (and fixed forward), which feeds the backtest, `forge calibrate` and the proof
report through `positive_any` only. The headline labels (L1 + L2) are untouched.

User docs: [../szz-labels.md](../szz-labels.md).

## Problem

The December 20 proof replay found that none of Forge's eight scores beat flagging the largest
PRs, and the draft policy keeps only Compliance and Security gating ([demotion.md](../demotion.md)).
Whether a score earns its place again depends on the labels it is measured against. The
owner's own repos have no reverts at all; they break by fixing forward. So most positives in
those repos come from blame-based labels (L3 SZZ and FF fixed forward), and those labels were
the weakest part of the ledger:

- `forge outcomes` already blamed fix PRs, but only fixes **titled** as fixes. A PR that says
  `Fixes #12` in its body, or closes an issue labelled bug, wasn't a fix.
- Blame stopped at the PR that **moved** code (`git blame -w` without `-M -C`), so a refactor
  that moved a function took the blame for every bug later fixed in it.
- **Test files** were blamed like code: a fix that updates an assertion labelled the PR that
  wrote the test.
- A fix that **renamed** or moved lines blamed the PRs that wrote them, though nothing about
  them was wrong. [validation-plan.md](../validation-plan.md) promised RA-SZZ (refactoring
  lines ignored); the code didn't do it.
- `#` lines in C and C++ (`#include`, `#define`) were skipped as comments.
- A fix that deleted a file, or renamed one, blamed every line of the old file.
- There was no way to see **which lines** made a label, so the hand check of 50 L3 labels the
  plan asks for (§9) couldn't be done.

## The backlog item and the goal it serves

| | |
|---|---|
| Item | FRG-10 "SZZ labels for reverts and follow-up fixes" (P0, ~3 days) |
| Verification | The labelling script is deterministic: same clone and cutoff, same digest |
| Validation | A manual audit of 50 labels agrees. **Not done here**: it needs a person. This item ships the sheet generator and the scorer |
| Goal | Ground truth the proof can trust ([validation-plan.md §2](../validation-plan.md#2-ground-truth-what-counts-as-a-regression), §9 "SZZ label noise") |
| Feeds | FRG-11: each dimension's AUC against size and churn on the robustness label set |

## Goals and non-goals

Goals:

- Fixes found from the title, from issue links in the PR's own message, from issues labelled
  as bugs, and from reverts.
- Blamed lines that exclude whitespace, comments, blank lines, test files, deleted files,
  moves and detectable renames, with blame that follows moved code to its author.
- Every label backed by its blamed lines (`outcomes.szz_links`), with the fix's date and lag.
- No future information: only fixes reachable from the cutoff; links stable as history grows.
- Deterministic output with a digest; a seeded, order-independent audit sample; an agreement
  score with a confidence interval.
- No new dependencies, and no change to `outcomes.label`'s signature or any public function.

Non-goals:

- Fetching issue labels from GitHub (the caller passes `--bug-issues`; a fetcher is a
  follow-up that can reuse `github_history`).
- Full refactoring detection (RA-SZZ's RefDiff is Java-only); only moves and renames here.
- Meta-change filtering (MA-SZZ: merge commits, branch changes, property changes) beyond what
  first-parent blame already does.
- Changing how L3 is used: it stays out of the headline.

## Design

1. **Fixes** (`_Ledger._fixes`). For each first-parent commit with a parent, in order: a revert
   (`Revert "…"` title or `This reverts commit` in its message) is `revert`; a fix title is
   `title`; otherwise `szz.issue_reason` reads the PR's own message: a fix keyword naming an
   issue is `fixes-issue`, a close or resolve keyword naming an issue in `bug_issues` is
   `bug-issue`. Member commits of a merged branch don't count.
2. **Lines** (`szz.changed_lines`). One `git diff -U0 -w -M` of the fix against its first
   parent, parsed per file. Only files with both an old and a new path, a code suffix and no
   test path. More than `max_files` such files: nothing (as before). Per hunk: a rename-only
   hunk is skipped; otherwise each deleted line that isn't blank, a comment (`#` in Python,
   `//`, `/*`, `*` elsewhere) or re-added anywhere in the fix is kept, numbered at the parent.
3. **Blame** (`szz.blame`). `git blame --line-porcelain -w -M -C --first-parent <parent> -- <path>`
   over the whole file, keeping the wanted lines. `-L` ranges were tried first and missed
   moves: git's move detection needs the whole moved block, and one changed line is below its
   threshold (20 alphanumeric characters for `-M`, 40 for `-C`).
4. **PRs and labels** (`_Ledger.trace_fixes`). Each origin commit maps to the first-parent
   commit that brought it in. A target that is the fix itself or merged after it is dropped.
   Each blamed line becomes a `szz.Link`. Each distinct target gets L3 (within `szz_days`)
   unless the fix reverted it (it already has L1), and FF (within `fixed_forward_days`)
   unless the fix is a revert.
5. **Cutoff.** `head` is the cutoff, by ancestry, not by timestamp (commit dates can be wrong,
   as the Risk leakage test in PR #46 shows). Blame runs at each fix's parent, so a link that
   exists at one cutoff is identical at any later one.
6. **Determinism.** Diffs and blames are parsed in git's order and every result is sorted;
   `szz.digest` hashes the links as sorted JSON lines.
7. **Audit** (`forge szz-audit`, `forge szz-agreement`). One row per (target, fix); rows are
   ranked by SHA-256 of `seed:target:fix`, so the sample is independent of order and nested
   across sizes. The agreement is yes ÷ (yes + no) with a Wilson 95% interval.

```mermaid
flowchart TD
  H[first-parent history up to --head] --> F{fix?}
  F -->|title / Fixes #N / bug issue / revert| D[git diff -U0 -w -M parent..fix]
  F -->|no| X[not a fix]
  D --> S[code files only; skip tests, deleted files, >10 files]
  S --> L[deleted lines minus blank, comments, moved lines, rename-only hunks]
  L --> B[git blame -w -M -C --first-parent at parent, whole file]
  B --> P[origin commit to merged PR]
  P --> K[szz.Link per line]
  K --> L3[L3 within 365 days, unless the fix reverted it]
  K --> FF[FF within 7 days, unless the fix is a revert]
  K --> A[forge szz-audit: digest, seeded sheet]
  A --> G[forge szz-agreement: rate and Wilson interval]
```

## Alternatives

| Alternative | Why not now |
|---|---|
| Leave L3 as it was | The plan's hand check was impossible and moves, tests and renames were blamed |
| PyDriller's SZZ | A new dependency, and in Rosa et al. (ICSE 2021) it scored like plain B-SZZ |
| R-SZZ (keep only the most recent blamed commit per fix) | The best precision in Rosa et al., but it drops every other introducing PR; worth testing on the audit sheet as a ranking, not as the default (follow-up) |
| B-SZZ's issue-date filter (drop blamed commits after the bug report) | Needs issue creation dates, which the ledger doesn't have offline |
| V-SZZ / line-history tracking per line | Much slower than blame and no clear gain in published comparisons for PR-level labels |
| `-L` line ranges instead of whole-file blame | Faster, but misses moved blocks (tested) |
| A time cutoff (`--until`) | Commit dates can be backdated; ancestry can't be |

## Testing

`tests/test_szz.py`, all on tiny repositories built in the test:

- a bug written in PR #2 and fixed in PR #6 labels #2 (L3) with the fix, path, text and a lag
  of 40 days;
- a whitespace-only PR and a move-to-another-file PR in between are looked through;
- lines in test files are never blamed;
- fixes that change only whitespace, comments or line order blame nothing;
- a revert gives the reverted PR L1 only, while SZZ on the revert finds it;
- `Fixes #N` makes a fix, `Closes #N` only with `--bug-issues`;
- rename-only hunks are skipped; switching to an existing variable is not a rename;
- the cutoff keeps later fixes out, and later history never changes earlier links;
- links, digest and audit rows are identical across runs and input orders; a larger sample
  contains the smaller one;
- the agreement score and the CLI round trip.

Existing outcome, fixed-forward, replay, calibrate, shadow and drift tests pass unchanged.

## Risks

- **SZZ's known false positives.** Rosa et al. (ICSE 2021) built an oracle of 1,930 fixes whose
  developers named the bug-introducing commit. Precision was 0.39 for B-SZZ, 0.45 for AG-SZZ,
  0.36 for MA-SZZ and 0.66 for R-SZZ (recall 0.69, 0.60, 0.64 and 0.57), so a blame-based label
  points at the wrong commit more often than not. Neto, da Costa and Kulesza (SANER 2018) found
  19.9% of lines removed in fixes were refactoring and RA-SZZ removed 20.8% of flagged lines.
  This implementation sits between AG-SZZ and RA-SZZ; expect precision near 0.5. That's why L3
  stays out of the headline and why the 50-label audit must come before L3 decides anything.
- **Missed bugs.** Fixes that only add lines (a missing check) blame nothing; this is a known
  SZZ blind spot. Deleted files are no longer blamed, which may miss a few real ones.
- **Rename heuristic.** A fix that replaces a function with a new one and deletes the old may be
  read as a rename. The function bodies are still blamed; only the call-site hunk is skipped.
- **Moved-line heuristic.** A deleted line the fix adds back anywhere is skipped, including
  short common lines (`return None`). That loses some true lines, never adds false ones.
- **Cost.** Whole-file blame with `-M -C` is slower than `-L` ranges on very large files.
  Fixes are capped at 10 code files, and FF/L3 share one pass.
- **Label drift.** PRs that had L3 or FF before may lose them (moves, tests) or gain them
  (issue-linked fixes). Replays and calibrations made before this change aren't comparable
  label for label; re-run `forge replay` after merging.

## Follow-ups

- **Run the audit**: 50 labels on the Tier A repos, by the owner; record the agreement in
  validation-plan.md. If agreement is below about 0.6, try R-SZZ as the label and re-audit.
- **FRG-11**: report each dimension's AUC against size and churn on L3/FF separately from L1/L2,
  using the audited agreement to bound how much the robustness set can be trusted.
- Fetch bug-labelled issue numbers with `github_history` and pass them to `forge outcomes`
  (needs a new option there, after the open review-label PR merges, to avoid conflicts).
- Issue-date filtering once issue dates are fetched.
- An MCP tool for the audit sheet, if agents are to prepare it.
