# Globs written as `vendor/` or `./src/**` match what they name

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. No built-in pattern changes meaning; only patterns a repository writes with a leading `./` or `/`, or a trailing `/`, start matching.

## Problem

`forge.globs.match` compiled a pattern character by character, so:

- `vendor/` became the regex `vendor/` and needed the path to end in a slash. Changed paths are files, so it matched nothing.
- `./src/**` and `/src/**` needed the path to start with `./` or `/`. Paths from git never do, so these matched nothing either.

Both spellings are how people write directories in `.gitignore`, CODEOWNERS and ESLint overrides, and nothing rejected them. Every place that reads a repository's globs went quiet instead:

| Setting | What silently didn't happen |
|---|---|
| `auto_approve.protected_paths` | the path wasn't protected, so a PR touching it could be auto-approved |
| `.forge/risk-profile.yaml` rules | the rule never applied; files took the profile's default criticality, which can be under `max_criticality` and lets auto-approval through, and Risk and Breaks score them lower |
| standards `paths` / `exclude`, `tests.paths` | a rule never fired, an exclude never excluded, a test path didn't count as tests |
| lint `per_file_ignores` (including ESLint overrides adopted as `src/`) | the ignore never applied |
| custom dimensions, drift, qualification footprints | the glob covered no file |

## Fix

`globs._normalise` rewrites the pattern before it compiles:

- leading `./` (repeated) and `/` are dropped: every Forge glob is already relative to the repository root, so they add nothing;
- a trailing `/` becomes `/**`: a directory covers everything under it.

The pattern stays anchored at the root, like every other Forge glob (`CODEOWNERS` matches only the root file; the defaults spell `**/CODEOWNERS` for any depth). So `vendor/` is `vendor/**`, not gitignore's "a `vendor` directory at any depth". Anyone who wants any depth writes `**/vendor/`.

## What can move

Only repositories whose own config uses these spellings, and only toward what the config says:

- auto-approval decisions: more PRs held for protected paths or criticality;
- Risk, Breaks and custom-dimension scores: files under a directory rule get that rule's criticality;
- Compliance: standards rules scoped to `dir/` now fire, excludes and lint ignores written that way now apply (this last one drops findings, as the repository's config asks).

Patterns without these spellings compile to the same regex as before; the existing tests are unchanged.

## Trade-offs and assumptions

- Root anchoring over gitignore's any-depth reading of `vendor/`. Forge's globs have always been anchored, and the any-depth reading would make the same text mean different things with and without the slash.
- Fix in the matcher, not by rejecting these patterns at load time. Rejecting would be clearer for new config but would break policies that are already merged, and the meaning is not in doubt.
- "Most specific rule wins" in risk profiles still compares the patterns' written length, so `./src/**` counts two characters longer than `src/**`. That only matters between two rules of nearly the same length.

## Tests

`tests/test_glob_dir_prefix.py`: the spellings match (and nested or look-alike paths don't), plain globs are unchanged, a protected `vendor/` holds auto-approval, and a `src/payments/` profile rule gives its files criticality 0.9 and holds auto-approval. All of these fail on `main`.
