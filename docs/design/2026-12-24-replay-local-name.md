# `forge replay .` records the clone's name, not `.`

Status: **built** (bug fix). December 24, 2026. No locked spec, score, gate or fingerprint
changes.

## Problem

Without `--name`, `forge replay <repo>` named the replay after the text of its argument:
`args.repo.rstrip("/").removesuffix(".git").split("/")[-1]`. That suits a URL or a path that
ends in the clone's directory, but not the local forms people type:

| Argument | Recorded name on `main` |
|---|---|
| `.` or `./` (as docs/review-label.md shows) | `.` |
| `..` from a subdirectory | `..` |
| `<clone>/.git` | empty |

The name goes into `plan.json`, every row's `repo` field and the `backtest.md` title. Run from
inside two clones and pooled, both replays are called `.`: `forge proof-report` puts both
repositories in one per-repository line, and `forge proof-coverage` keeps only one of the plans
(its table is keyed by repository), so a shard gap in the other one doesn't show.

Reproduced on `main` (25101e9): `forge replay . --controls-per-positive 0` in a clone named
`flask` writes `"repo": "."` and `# Backtest: .`; two clones replayed that way give one `| . |`
coverage row.

## Fix

`forge.commands.replay.repo_name(repo)`: when the argument is a local directory (the same test
`_checkout` uses to decide not to clone), the name is that directory's own name after making the
path absolute, with `<clone>/.git` naming the clone and a bare `name.git` giving `name`. Anything
else (a URL) keeps the old rule. `--name` still wins.

## What can move

- `plan.json`'s `repo` and digest, each row's `repo`, the backtest report title, and the
  per-repository lines of `forge proof-report` and `forge proof-coverage`, only for replays run
  without `--name` on `.`, `..`, a path ending in `/.git` or another relative path whose last
  part isn't the clone's name.
- No score, gate, fingerprint, label or weight changes. The *Proof replay* workflow passes
  `--name` and is unaffected.

## Trade-offs and assumptions

- **Resuming an old replay.** The plan digest includes the name, so rerunning `forge replay .`
  into an output directory made before this fix is refused as "another plan". Pass `--name .`
  to resume it as it was, or use a new `--out`.
- **Absolute, not resolved.** The path is made absolute without following symlinks, so a clone
  reached through a link is named after the link the user typed, not the link's target.
- **URLs unchanged.** A scp-style URL without a slash (`host:repo.git`) still keeps the host
  part; that is a separate, rarer case and not changed here.
- The helper lives at the end of `commands/replay.py`, away from the lines open PRs #149 and
  #152 change.

## Tests

`tests/test_replay_local_name.py`, 7 tests: `.`/`./`, `..`, `../.git` and `<clone>/.git` give
the clone's name; named paths, a bare `name.git` and URLs keep their names; a symlinked clone
keeps the link's name; `forge replay .` writes the clone's name to `plan.json` and the report
title; `--name` still wins; `forge proof-coverage` lists two clones replayed from `.` as two
rows. On `main`, 6 fail (4 because `repo_name` doesn't exist there, 2 on the recorded name and
the coverage table) and the `--name` test passes.
