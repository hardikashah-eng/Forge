# C++ checks fail closed

Status: **built** (this PR). December 21, 2026. A follow-up to the Python (#66), TypeScript and Go (#68) and Rust (#69) fixes. No locked spec changes: Compliance v2 already says a check that can't run is gated by `on_check_error`. This makes the C++ runner report one.

## The bug

The C++ runner (`src/forge/runners/cpp.py`) read only diagnostics at a place in a file (`path:line:col: error: …`). A run that failed without one gave no finding and no failure, so the check read as run and clean.

**The type check where only g++ is installed.** The runner falls back to `g++` when no `clang++` is found, but always passed clang's `-fno-color-diagnostics`. GCC doesn't have that option: it documents `-fdiagnostics-color[=WHEN]` and `-fno-diagnostics-color` ([GCC, Diagnostic Message Formatting Options](https://gcc.gnu.org/onlinedocs/gcc/Diagnostic-Message-Formatting-Options.html)). g++ 13.3 answers `g++: error: unrecognized command-line option '-fno-color-diagnostics'`, exits 1 and reads no file. Every file passed the type check, whatever it held.

**A `-std` or flag the compiler rejects.** `clang++ -fsyntax-only -std=c++99x` exits 1 with `error: invalid value 'c++99x' in '-std=c++99x'` at no location (clang 18.1.3); so does `clang++: error: unknown argument`. A bad `toolchain.std` or `checks.typecheck.flags` passed the type check on every file.

**clang-format with a bad `.clang-format`.** With `--dry-run --Werror`, each needed change is an error tagged `[-Wclang-format-violations]` ([ClangFormat](https://clang.llvm.org/docs/ClangFormat.html): `--Werror` "changes formatting warnings to errors"; `-style=file` loads the `.clang-format`). An unknown key or bad value in that file prints `.clang-format:1:1: error: unknown key 'Foo'`, then `Error reading …`, exits 1 and formats nothing (clang-format 18.1.3). The runner only counted violation-tagged lines, so every file read as formatted. An unreadable file beside violations was lost the same way.

**clang-tidy that couldn't analyse the file.** Compiler errors come back as `clang-diagnostic-error`, "fundamental compilation failures that must be fixed before clang-tidy can perform its analysis" ([clang-tidy](https://clang.llvm.org/extra/clang-tidy/)). The runner skipped every such line. One at no place (`error: no such file or directory`, `error: invalid value … -std=…`) means the file wasn't analysed with the flags the standards asked for, and `Error: no checks enabled.` exits 1 with nothing on stdout. Both read as lint clean.

## The fix

All in `src/forge/runners/cpp.py`; `CppRunner.run` is unchanged.

- The type check passes `-fdiagnostics-color=never`, which both compilers take ([clang command line reference](https://clang.llvm.org/docs/ClangCommandLineReference.html) lists `-fdiagnostics-color=<arg>`; GCC as above). Output is captured, not a terminal, so colour was off either way.
- Type check: an error at a place in a file is a finding, as before. An error at no place, or a non-zero exit with no located error, records `typecheck` in `checks_failed_to_run` with the compiler's error text.
- Format: violation lines are findings, as before. Any other error (the config's own diagnostic, `No such file or directory`), or a non-zero exit with no violation, records `format` as failed to run. The source and caret lines clang-format echoes under each diagnostic are skipped, so code that reads like an error isn't mistaken for one.
- Lint: located `clang-diagnostic-error` lines stay the type check's business and are skipped, as before. An error at no place, or a non-zero exit with no error at all, records `lint` as failed to run. Findings parsed before it are kept.
- Reasons from several files are newline-joined (duplicates dropped, capped at 500 characters), as in #69.

The parsing moved into module helpers (`_scan`, `_compile_verdict`, `_format_lines`, `_format_verdict`, `_tidy_findings`, `_tidy_verdict`). Each touched method's cognitive complexity went down (`_typecheck` 13 → 4, `_tidy` 22 → 9), and no new helper is above 8.

## Trade-offs and assumptions

- **Clang's exit codes aren't documented** on the pages above, and neither are clang-format's or clang-tidy's for these cases. The rules rest on what clang, clang-format and clang-tidy 18.1.3 and g++ 13.3 did here: a failure is a non-zero exit, and errors at no place carry `error:` at the start of the line, after an optional `tool: ` prefix. A tool that words its errors differently still fails closed through the non-zero exit, unless it also prints a located error.
- **A bad flag now fails clang-tidy's lint check too, not just the type check,** even though clang-tidy 18 still ran its checks under its own defaults. Analysis under flags the standards didn't ask for isn't the verdict they asked for, and the type check already blocks on the same flag, so this adds no new block.
- **Failures in the base tree count too.** Compliance merges base and head check errors, as for every runner. A repo whose `.clang-format` is already broken on its target branch fails closed on every PR touching C++ until it's fixed. That's the existing rule, not new here.
- **A `.clang-tidy` file clang-tidy can't parse** still reads as run: clang-tidy prints the parse error and exits 0, having run the checks Forge selected on the command line. Forge's own checks are the verdict; the repo's extra options are lost, as before.

## Not changed

- A clang-tidy check that a standards rule names but this clang-tidy doesn't have is silently not run (no warning, exit 0), so the rule reads as clean. Finding it needs a `--list-checks` run; left for its own PR.
- g++ reports a missing header as `fatal error: x.h: No such file or directory`, which the runner files as `compile-error`, not `dependency-missing`. That's stricter than intended, not looser.
- With `WarningsAsErrors`, clang-tidy tags findings `[check,-warnings-as-errors]`, and the runner files `-warnings-as-errors` as a code of its own.
- The type check's tool is still reported as `clang` in `tool_versions` and on findings when it ran g++.
- #54 edits the same file (it names clang-tidy's base checks `BASE_CHECKS`). This PR keeps out of those lines, so the two merge in either order.

## Tests

`tests/test_cpp_checks_fail_closed.py`: fake tool results for each case (g++ rejecting the colour flag, a rejected flag, a bad `-std`, a silent failure, a located error, warnings, several files; a bad `.clang-format`, violations with an echoed line that reads like an error, an unreadable file beside violations, a silent failure, clean; clang-tidy with a missing input, a rejected flag beside findings, "no checks enabled", a located compile error, warnings), plus three runs of the real tools where installed (g++ on a broken file, clang++ with a bad `-std`, clang-format with a bad `.clang-format`). Fourteen of the twenty fail on `main`.
