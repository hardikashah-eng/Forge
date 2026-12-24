# detect-drift: a stale rule matches no file, not no code file

Status: **built** (bug fix). December 21, 2026. No spec, score or gate changes.

User docs: [../drift.md](../drift.md).

## Problem

`forge detect-drift` marks a reviewed risk-profile rule **stale** ("proposed: remove") when it
matches no file. It checked the rule against the files `propose-profile`'s scan measures: code
files with one of `profiling.CODE`'s extensions, outside test paths, `docs/`, `examples/`,
`vendor/` and `generated/`.

Risk scores more than that. Its spec's `build_paths` (`**/*.sql`, `**/*.proto`,
`**/migrations/**`, `.github/**`, `**/Dockerfile`, `pyproject.toml`, …) and code-like
extensions the scan skips (`.sql`, `.proto`) are units Risk gives a criticality from the
reviewed profile. So a reviewed rule such as `db/migrations/** → 0.9` was reported stale on
every run and, in the proposal, marked `status: proposed: remove`. A reviewer who trusted the
proposal would drop the criticality of the repo's schema migrations, CI workflows or API
definitions, which then silently lowers Risk on every PR that touches them.

Reproduction on `main` (`6e08ca5`): a repo with `db/migrations/0001_init.sql`,
`api/service.proto` and `.github/workflows/ci.yml` and a profile with rules for each; every
one of those rules came back `stale` with "matches no code file at this revision".

## Fix

`_stale` now checks each rule against every tracked file at the revision
(`git ls-tree -r -z --name-only`), which is what the module docstring and the user docs say
stale means ("a rule that matches no file any more"; "a directory is deleted"). `-z` keeps
names with non-ASCII or special characters as they are on disk, so `légal/**` isn't stale
because git quoted the path.

Hot spots, cooled areas and reverted files still use the scan's code files: those findings
compare with the draft, which only measures code.

## Trade-offs and assumptions

- A rule that matches only test, docs or vendored files is no longer reported stale, though
  Risk never scores tests. It is inert either way; reporting it would need drift to copy
  Risk's file filter (spec params plus each language's test standards), and a copy can drift
  from Risk. Proposing to remove a live rule is the costly mistake, so the check errs the
  other way.
- One extra `git ls-tree` per run; negligible next to the scan.

## What can change

- `forge detect-drift` (and MCP `detect_drift`): fewer `stale` rows; the proposal no longer
  marks rules for schema, CI, build or `.proto` files `proposed: remove`; the reason text is
  "matches no file at this revision".
- `--fail-on-drift` exit codes don't change (stale findings never raised anything).
- No dimension score, gate or fingerprint changes.
