# Fluff groups: added code grouped on the syntax tree

Status: **built** (backlog FRG-06b, P0, roadmap days 31–45, part of the fluff measure). December 21, 2026.

Nothing here changes a locked spec, a score, the gate or the scorecard's fingerprint. The groups are input for the removal test (FRG-06d); nothing in scoring reads them.

User docs: [../fluff-groups.md](../fluff-groups.md). Parent design: [fluff.md](fluff.md).

## Problem

The fluff measure takes each group of added code out of the PR and reruns the repo's checks. If the unit of removal is a raw diff hunk, most removals fail for reasons that say nothing about fluff: a new function is removed but its call stays, a hunk ends inside a statement, a block is left empty. Each of those wastes a build and a test run, and the budget is counted in runs (`max_runs: 50`). Perses and TRIM both show that syntax-aware units cut the number of runs sharply. [fluff.md](fluff.md#definitions) defines the groups; this item builds them.

## The backlog item and the goal it serves

| | |
|---|---|
| Item | FRG-06b "Group added code on the syntax tree: a new unit plus its call sites, else hunks per function" (P0, ~2 days) |
| Verification | Fixture diffs give the expected groups; removing any group still parses |
| Validation | On 20 baseline PRs the groups match how a reviewer would split the change |
| Feeds | FRG-06d removal test (single removals, joint check, greedy fallback over these groups) |
| Goal | Fluff measured with no LLM tokens, as a lower bound ([fluff.md](fluff.md#the-short-version)) |

## Goals and non-goals

Goals:

- A pure, deterministic function from (path, base text, head text, diff hunks) per file to a sorted list of groups with stable ids.
- Every group can be taken out and the file still parses; a group that can't is reported, never dropped.
- Python first, with the standard `ast` (no new dependency, testable everywhere).
- A debug view: `forge fluff-groups` prints the groups and writes them as JSON.

Non-goals:

- Running anything: builds, type checks and tests are FRG-06d.
- Exemptions (defensive code, docstrings, declared public API): FRG-06c/d apply them to groups.
- Scoring, gating, a spec, or an MCP tool.
- Other languages: listed as not grouped yet (see [Follow-ups](#follow-ups)).

## Design

Input per file: `FileChange(path, before, after, hunks, language)`. Hunks come from `git diff --no-renames -U0` between the merge base and the head (the canonical diff every dimension uses), or from `difflib` when a caller has only two texts.

1. **Prepare.** Skip deleted files and files with no added lines. List non-Python files and files that don't parse at the head or the base as not grouped.
2. **New and renamed units.** A unit (function, method or class, nested ones included) is new when its `def`/`class` line is added and its qualified name isn't in the base. Only top-most new units form groups; nested new units belong to their parent. A new unit whose body is identical (same `ast.dump`) to exactly one unit that disappeared from the same parent is a rename. Each claims every added line in its span, decorators included.
3. **Call sites.** For each new unit, every name, attribute or `from … import` on an added line that can refer to it (same scope rules as Python: a nested unit only inside its function; a method through attributes; a module-level unit anywhere in its file and in files that import its module). A reference inside another new unit records a `uses` edge and claims nothing. Otherwise its statement is claimed: the whole statement, climbing to enclosing statements whose header and block are entirely new; only the header of a compound statement that isn't entirely new; only the decorator for a decorator.
4. **The rest.** Each remaining added line goes to the innermost existing function covering it (`edit`), else to its file (`module`). Blank and comment lines follow the nearest code line of their hunk.
5. **Atomic modified hunks.** A hunk that replaces base lines is reverted as a whole, so all groups owning its lines are merged (union-find over group keys).
6. **Build.** Kind by precedence: new-unit, renamed-unit, edit, module. Id: `fg-` + 12 hex of SHA-256 over the sorted keys `(kind, path, qualname)`; no line numbers, so a push that only moves code keeps the ids. Sort by path, first line, id.
7. **Removal check.** For each group, revert its lines in every file it touches (drop added lines, put back the base lines of its modified hunks) and `ast.parse` the result. Failures are recorded on the group with the parser's message.

`collect(ctx)` wraps this for a PR: changed files the standards cover, test paths, trusted test paths and runner config excluded as the oracle, and a sealed `FluffGroups` report (base, head, Python version, SHA-256 fingerprint).

### Architecture

```mermaid
flowchart LR
  ctx[open_context: base, head, policy trees] --> ch[changes_of: changed code files,<br/>tests listed as oracle]
  ch --> diff[git diff -U0 per file → hunks]
  diff --> g{{group: pure}}
  subgraph g2 [group]
    prep[parse base and head with ast] --> units[new and renamed units<br/>claim their spans]
    units --> calls[call sites: whole statements,<br/>uses edges between new units]
    calls --> rest[the rest: innermost existing function,<br/>else the file]
    rest --> atomic[modified hunks kept whole<br/>union-find]
    atomic --> build[kinds, stable ids, sort]
    build --> check[revert each group, ast.parse]
  end
  g --> g2
  check --> rep[(FluffGroups, sealed)]
  rep --> cli[forge fluff-groups: Markdown, JSON]
  rep -.later.-> d[FRG-06d removal test]
```

### Where the code lives

Following CONTRIBUTING.md, no shared file changes: `src/forge/fluffgroups.py` (the grouping), `src/forge/commands/fluff_groups.py` (`forge fluff-groups`), `tests/test_fluff_groups.py`, `docs/fluff-groups.md`, this record, and one link in [fluff.md](fluff.md)'s definition of a group.

## Alternatives considered

| Option | Pros | Cons | Why not now |
|---|---|---|---|
| **Raw hunks as groups** (TRIM's hunk-level delta debugging) | Trivial; language-neutral | Removing a new function's hunk without its call breaks the build; hunks cut statements; wastes runs | The fluff design requires syntax-tree groups so removals can build |
| **One group per added statement** (finest grain) | Most precise lower bound | Many more groups than `max_groups: 24`; most single removals fail; O(n) runs grow with statements | Coarse-to-fine needs coarse units first; finer splitting can come later inside a removable group |
| **A full call graph / type inference** (pyright, jedi) | Fewer false call-site matches | A new dependency in the trusted path, slower, version-sensitive | Name matching only over *added* lines over-claims rarely and never splits a statement |
| **Merging new units that call each other** | Simple dependency handling | A fluff caller merged with a needed callee makes both look needed | `uses` edges keep them apart and let FRG-06d try callers first |
| **tree-sitter for every language now** | One code path for five languages | The Python path is what can be tested here; per-language statement and scope rules need their own fixtures | Python first, as the backlog item says; others listed as not grouped |

## Testing

`tests/test_fluff_groups.py`; every test also checks that each added line is in exactly one group and that every group's removal parses:

| Behaviour | Test |
|---|---|
| New function + call sites (multi-line call) → one group; removal gives back the base | `test_new_function_and_its_call_sites_are_one_group` |
| Call site in another file through its import; a file that doesn't import it isn't claimed | `test_a_call_site_in_another_file_joins_the_group_through_its_import` |
| New unit calling a new unit → two groups and a `uses` edge | `test_a_new_unit_that_names_another_records_the_dependency` |
| A line naming two new units merges them | `test_a_line_naming_two_new_units_merges_them` |
| New method and its attribute calls | `test_a_new_method_and_its_attribute_calls` |
| A new block around a call site goes with it | `test_a_new_block_around_a_call_site_goes_with_it` |
| Edits inside two functions → two groups; modified lines restored | `test_edits_inside_two_functions_are_two_groups` |
| Module-level hunk → one module group | `test_a_module_level_hunk_is_one_group_per_file` |
| Decorators: added to an existing function, multi-line, on new functions | `test_decorators`, `test_a_decorator_naming_a_new_unit_joins_its_group` |
| Nested new function in an existing one; nested in a new one | `test_nested_functions` |
| Renamed unit → reverts to the old name everywhere | `test_a_renamed_unit_takes_its_call_sites_and_reverts_to_the_old_name` |
| Deleted-only diff → no groups | `test_a_deleted_only_diff_has_no_groups` |
| Other languages, unparsable files, stubs → not grouped | `test_other_languages_and_unparsable_files_are_listed_not_grouped` |
| A group that can't be taken out is reported, not dropped | `test_a_group_that_cannot_be_taken_out_cleanly_is_reported_not_dropped` |
| Determinism (input order, repeated runs), sorted output | `test_grouping_is_deterministic_and_ordered` |
| Ids survive moved lines | `test_ids_survive_a_push_that_only_moves_lines` |
| Git hunk parsing | `test_parse_diff_reads_git_hunks` |
| From a real git PR: tests excluded, Go listed, sealed and reproducible | `test_collect_from_a_pr` |
| CLI prints and writes JSON | `test_cli_prints_groups_and_writes_json` |
| Changes no score: only the command module reads it | `test_grouping_changes_no_score` |

Smoke run on Forge's own history: `forge fluff-groups` on 11 recent non-merge commits of `main` (8 of them change Python) gave 117 groups, all removable with the file still parsing, and identical fingerprints on repeated runs; the largest (35 groups) took about a second.

**Validation (not run yet; needs network and a reviewer).** Take 20 PRs from the Run 2 baseline set in [docs/baseline](../baseline/README.md) (four per project, preferring PRs with at least two Python files), run `forge fluff-groups --base <merge-base> --head <PR head> --json` on each, and have a reviewer who hasn't seen the output split each PR into independently removable changes. Score each PR as matched when every reviewer piece is one group or a union of whole groups, and every group lies within one reviewer piece or is a documented over-claim. Target: 16 of 20 matched; record mismatches by cause (name over-claim, merged modified hunk, module-level imports) in this record.

## Risks

- **Name over-claim.** A new unit with a common name (`get`, `run`) claims unrelated added call lines. Groups get larger, never broken; the validation counts how often.
- **Merging through modified hunks.** A hunk that both edits a line and adds a function next to it merges two logical changes. Rare in practice because git's indent heuristic splits such hunks; measured in validation.
- **Parse ≠ build.** A group that parses may still not build (its module group holds the imports). FRG-06d's build and type check are the real oracle; this check only keeps the removal test from wasting runs on syntax errors.
- **Python version.** `ast` positions can differ slightly across versions; the version is recorded and is part of the fingerprint.

## Follow-ups

1. **FRG-06d** removal test over these groups, using `uses` to order single removals and the joint check.
2. Record `uses` edges from new units to the module group that holds their imports, so the greedy fallback can keep them together.
3. Other languages through the code model's tree-sitter grammars (functions and statement spans exist for Go, Rust, TypeScript and C++); each needs its own statement and scope rules and fixtures.
4. Run the 20-PR validation above and record the result here.
5. A README status line for step 8 once PR #50 has merged (left out to avoid editing the same paragraph).
