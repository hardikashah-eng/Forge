# Rust checks fail closed

Status: **built** (this PR). December 21, 2026. A follow-up to the Python (#66) and TypeScript and Go (#68) fixes. No locked spec changes: Compliance v2 already says a check that can't run is gated by `on_check_error`. This makes the Rust runner report one.

## The bug

The Rust runner read two tool results as "clean" when the tool had given no verdict.

**rustfmt.** `rustfmt --check` exits 0 when nothing would change and 1 when something would ([rustfmt README](https://github.com/rust-lang/rustfmt)). It also exits 1 when it can't format at all: a parse error, an `--edition` it doesn't take, a bad `rustfmt.toml`, a missing file (seen with rustfmt 1.9.0). The runner only made a finding for exit 1 *with* `Diff in` on stdout, and treated everything else as formatted. So a bad `toolchain.edition` in a repo's standards passed the format check on every file, and so did a file rustfmt couldn't parse.

**cargo clippy.** Cargo exits 0 when it succeeds and 101 when it "failed to complete" ([cargo docs, EXIT STATUS](https://doc.rust-lang.org/cargo/commands/cargo-check.html)). Clippy warnings alone exit 0; only errors fail the build ([Clippy usage](https://doc.rust-lang.org/stable/clippy/usage.html)). The runner treated a failed run as "no verdict" only when the JSON output held **no** compiler messages at all. Two kinds of failed run do print messages:

- An error at no place in the code. A bad flag in `checks.lint.flags`, such as `--cfg=foo(`, makes rustc print `invalid --cfg argument` as a compiler message with no span, and cargo exits 101. The runner saw messages, recorded no finding (no span) and reported type check and lint as run and clean.
- Warnings, then a failure. Warnings from one package, then a build script or later step that fails. The earlier warnings counted as messages, so the rest of the build counted as checked.

**Lints clippy won't run.** Standards rules switch on lints with `-W clippy::<name>`. A name this clippy doesn't know gives a warning (E0602) with no span and exit 0; a removed lint is accepted with a warning and checks nothing. Either way the rule wasn't checked and the lint check read as clean.

## The fix

All in `src/forge/runners/rust.py`; the runner's public surface (`RustRunner.run`) is unchanged.

- `rustfmt`: exit 0 is formatted; exit 1 with a diff is a format finding (as before); anything else records `format` in `checks_failed_to_run` with rustfmt's first error line and location.
- `cargo clippy`: a non-zero exit is a verdict only when the compiler reported an **error at a place in the code** (a primary span). Otherwise both requested checks fail to run, with the span-less error text, or cargo's last stderr line. Findings parsed before the failure are kept.
- A lint the standards name that clippy reports as unknown (E0602) or removed fails the `lint` check, naming the lint. A renamed lint still runs and is fine.
- Reasons from several files or crates are kept (newline-joined, capped at 500 characters), not overwritten.

The parsing moved into small helpers (`_rustfmt_verdict`, `_clippy_verdict`, `_clippy_message`) so `RustRunner.run` stays within the Complexity budget.

## Trade-offs and assumptions

- **A file rustfmt can't parse fails the format check instead of passing it.** The PR's syntax error is also reported by the type check (clippy, or the code model's parser without `--allow-exec`), so the scorecard shows both. A gate that blocks on either is right for code that doesn't parse.
- **Failures in the base tree count too.** Compliance merges base and head check errors, as for every runner. A base file rustfmt can't parse would make every PR touching it fail closed. That's unlikely on a target branch and is the existing rule, not new here.
- **A repo that denies warnings through cargo config** (`build.warnings = "deny"`) and has only warnings would now read as "could not run" rather than as warnings. The warning findings are still listed. With `-D warnings` in the flags instead, warnings come back as located errors and are a verdict as before. Not seen with cargo 1.97 and `--message-format=json` (exit stayed 0), so it's an assumption, not a measured case.
- **Unknown and removed lints are matched on E0602 and the text "has been removed"** under `renamed_and_removed_lints`. If rustc rewords that message, a removed lint would read as run again (fail open, as today), never as a false block.

## Not changed

- `rustfmt <file>` also checks the out-of-line modules that file declares, and a diff in one of them is attributed to the changed file. Base and head see the same diff, so it isn't counted as new; reporting the real path is a separate fix.
- With `-D warnings` in the flags, clippy lints come back at level error and are filed as `type`/`rustc` findings rather than `lint`/`clippy`. Their codes (`clippy::…`) still tier them correctly.
- C++ (`runners/cpp.py`) has the same class of bug, left for its own PR because #54 edits that file. `clang++ -fsyntax-only` with a `-std` it doesn't take exits 1 with an error at no location, read as clean. Where only `g++` is installed, it rejects `-fno-color-diagnostics` on every file, so the type check always reads as clean. `clang-format` with a bad `.clang-format` exits 1 with an error that has no `[-Wclang-format-violations]` code, read as formatted.

## Tests

`tests/test_rust_checks_fail_closed.py`: fake tool results for each case (parse error, bad edition, odd exit code, diff, clean; span-less error, warnings then failure, located error, warnings at exit 0, no output; unknown, removed and renamed lints; several files), plus two runs of the real tools where installed (a parse error through rustfmt, a bad `--cfg` through cargo clippy). Ten of the sixteen fail on `main`.
