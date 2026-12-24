# SZZ labels and the hand audit

`forge outcomes` gives a merged PR the **L3 SZZ** label when a later bug fix changed lines that
`git blame` traces back to it: the PR *introduced a defect fixed by* that fix. Each label names
the fix (`by`), and how many days after the merge it came (`days`). L3 counts in
`positive_any`, the robustness label set, never in the headline (L1 + L2)
([validation-plan.md §2](validation-plan.md#2-ground-truth-what-counts-as-a-regression)).

Design record: [design/2026-12-21-szz-labels.md](design/2026-12-21-szz-labels.md).

## Which PRs are fixes

A first-parent commit (merged PR) is a fix when:

| Reason | When |
|---|---|
| `title` | its title says fix, fixes, fixed, bugfix or hotfix (conventional `fix:` too) |
| `fixes-issue` | its own message names an issue with a fix keyword: `Fixes #12`, `fixed owner/repo#12` |
| `bug-issue` | its message closes or resolves an issue that's labelled as a bug (`--bug-issues`) |
| `revert` | it reverts another PR. The reverted PR already has L1, so SZZ adds no L3 to it |

`Closes #12` alone isn't a fix: issues are features as often as bugs. Commits inside a merged
branch don't make the PR a fix; a "fix lint" commit on a feature branch is not a bug fix.

## Which lines are blamed

From `git diff -U0 -w -M` between the fix's first parent and the fix:

- only code files (Python, Go, Rust, TypeScript, C and C++), never test files
  (`tests/`, `test_*.py`, `*_test.go`, `*.spec.ts`, …) and never deleted files;
- not blank or comment lines, and not whitespace-only edits;
- not lines the fix moved: a deleted line the same fix adds back anywhere;
- not rename-only hunks: identifiers renamed one-to-one, the old name gone from the new file
  and the new name absent from the old one (switching to another existing variable is a real
  change and stays blamed);
- not at all when the fix changes more than 10 code files (a sweep, not a fix).

Each remaining line is blamed at the fix's parent with `git blame -w -M -C --first-parent`
over the whole file, so blame looks through whitespace changes and code moved within or
between files to the PR that wrote the line. Whole-file blame matters: git only recognises a
moved block when it sees the whole block.

## No future information

Labels only use the history *after* a PR merged, and only fixes reachable from `--head`, so
`--head` is the cutoff. Each fix is blamed at its own parent, so a link that exists at one
cutoff is unchanged at any later one; later history only adds links. Scores, for their part,
only see history up to the merge base (the Risk leakage test pins that).

## The audit sheet

SZZ is noisy: in the best published comparison against a developer-informed oracle, blame-based
variants point at a commit that didn't introduce the bug in more than half their answers (see the design
record). The validation plan asks for a hand check of 50 L3 labels before L3 is trusted.

```sh
forge szz-audit . --sample 50 --seed 0 --out szz-audit.csv --links-out szz-links.jsonl
# open szz-audit.csv, write yes, no or unsure in the verdict column
forge szz-agreement szz-audit.csv
```

`forge szz-audit` prints how many labels and blamed lines it found and a **digest** (SHA-256 of
the sorted links): the same clone and `--head` give the same digest on every run. The sheet has
one row per label: the PR that introduced the line, the fix, its reason, date and lag, the
number of blamed lines and up to three of them (`path:line text`). The sample is chosen by
hashing each label with the seed, so it doesn't depend on order, and a larger sample contains
the smaller one. `--bug-issues` takes issue numbers labelled as bugs (one per line, or a JSON
list), fetched however you like.

`forge szz-agreement` prints the judged count, agreements, disagreements, unsure and blank
rows, the agreement rate (yes ÷ (yes + no)) and its Wilson 95% interval.
