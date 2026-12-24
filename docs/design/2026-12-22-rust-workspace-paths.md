# Rust clippy findings in a Cargo workspace

Status: **built**. December 22, 2026. No locked spec changes.

## The bug

The Rust runner runs `cargo clippy` in the nearest directory with a `Cargo.toml` above each changed file, then reads each JSON diagnostic's `file_name` against that directory. Cargo runs rustc from the **workspace root**, so in a workspace `file_name` is relative to the root (`crates/core/src/lib.rs`), not to the member. Forge joined it to the member and reported:

| Workspace with members `crates/core` and `crates/app`, `app` depends on `core`, both changed | On `main` | With this change |
|---|---|---|
| Warning in `crates/core/src/lib.rs` line 3 | `crates/core/crates/core/src/lib.rs`, snippet empty, **and** `crates/app/crates/core/src/lib.rs` (the `app` run repeats its dependency's warning) | `crates/core/src/lib.rs`, snippet `return v;`, once |
| Warning in `crates/app/src/lib.rs` line 3 | `crates/app/crates/app/src/lib.rs`, snippet empty | `crates/app/src/lib.rs`, snippet `return v;` |

Reproduced with cargo 1.97 on `main` (see `tests/test_rust_workspace.py`). A single crate at the repo root, or a crate that is its own workspace in a subdirectory, was already right: there the crate is the root.

## What users saw

- Scorecard, SARIF and annotations point at files that don't exist.
- A member that another changed member depends on is charged twice: the two copies have different (wrong) paths, so the runner's de-duplication misses them.
- Rule `paths`/`exclude` and `checks.lint.per_file_ignores` are matched against the wrong path. A rule scoped `crates/*/src/**` never applies to a member's findings (the third segment is `crates`, not `src`); an exact path or a per-file ignore for a member never matches.
- Snippets are empty, so base and head findings match on code, path and message only.
- A workspace member never got `--locked`: the lock file lives at the workspace root, not in the member.

## The fix

`forge.runners.cargo_workspace.clippy_targets` asks `cargo locate-project --workspace --message-format plain` for each changed crate's workspace root. Clippy then runs in that root with `--manifest-path <member>/Cargo.toml`, so:

- `file_name` is read against the directory it is relative to;
- the check is still limited to the member whose files changed;
- `Cargo.lock` is looked for where cargo keeps it.

If cargo can't place the crate (a broken manifest, cargo missing, odd output), the crate is its own root, as before, and the clippy run reports the error.

The helper is a new module so the edit to `rust.py` stays to one import and the loop header, away from the lines open PR #69 rewrites.

## Trade-offs and assumptions

- One extra `cargo locate-project` call per changed crate. It reads manifests only; it builds nothing and runs no build scripts.
- A workspace member now runs with `--locked` when the workspace has a `Cargo.lock`, as a single crate already did. A PR that edits a member's dependencies without updating the lock file now gets "failed to run" (status incomplete) instead of cargo resolving afresh.
- When clippy fails to run, the reason names the workspace root (for example `.`), not the member.
- Two changed members of one workspace still mean two clippy runs, as before. One run with several `-p` flags would be faster but needs package names; left for later.
