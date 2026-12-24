# Finding snippets: count lines the way the checkers do

Status: **built**. December 24, 2026.

## Problem

Every runner (Python, Go, Rust, TypeScript, C++) and the built-in rule check take a finding's
`snippet` from `forge.runners.read_line`, which split the file with `str.splitlines()`. That
method also breaks lines at form feed, vertical tab, U+001C to U+001E, U+0085, U+2028 and
U+2029. Python, Go, Rust and C/C++ checkers count none of these as line ends; form feeds in
particular are common section breaks in Python and C sources.

So below the first such character, every finding got the text of a line above its own as its
snippet. The snippet is part of `Finding.key()`, which `findings.split_new` uses to tell a
PR's new findings from ones already on the target branch. A PR that only edited the line
above an old finding (a comment, say) made that old finding look new, and Compliance charged
the PR for it. The scorecard's JSON also showed the wrong source line.

## Change

`read_line` now splits on `\n`, `\r\n` and `\r` only. For `.js`, `.jsx`, `.mjs`, `.cjs`,
`.ts`, `.tsx`, `.mts` and `.cts` files it also breaks at U+2028 and U+2029, because ESLint
and `tsc` count them as line terminators. The function's signature and its callers are
unchanged.

## What can move

- **Compliance score and gate**: only for files that contain one of those characters above a
  finding. Old findings stop being counted as new when the PR edits nearby lines; in rare
  cases a finding that was hidden by a matching shifted snippet now counts as new.
- **Finding snippets** in scorecard JSON and anything else that shows them.
- Nothing else: line numbers, tiers and penalties don't change.

## Trade-offs and limits

- The line-end rule is chosen by file extension, not by the runner that produced the
  finding. A TypeScript file with a non-standard extension keeps the non-JavaScript rule.
- A lone `\r` still ends a line for every language. Python, ruff and clang count it; Go and
  Rust don't, but a lone `\r` in their sources is rare and this matches the old behaviour.
- `rulecheck` finds `imports` hits with its own `splitlines()` line count, so those line
  numbers can still be off by one after a form feed. That module has open PRs and is left
  for a follow-up.
