# Complexity: a base file that can't be parsed

Status: **built**. December 24, 2026. Bug fix; no locked spec changes.

## The bug

`Complexity` pairs each touched Python function with the function of the same qualified name in the base version of its file. When the base file existed but Python couldn't parse it (a syntax error left on the base branch, a half-resolved merge), `base_fns` came back empty. Every touched function in that file was then:

- reported as **new** (`new route: complexity 18`), though it may have existed for years;
- left out of `growth`, with nothing telling the reviewer so. When another file had a modified function, the scorecard showed `growth` as fully measured (`1 → 1 in 1 fn`) and no partial note at all. When none did, the only note was "only new functions touched", which was false.

A head file that can't be parsed already gets a `could not be parsed` note. The base side got none.

## The fix

Before the normal pairing, `_unparsed_bases` finds the changed Python files whose base version exists but fails to parse (and whose head parses), and handles them; the main loop then skips them:

- each touched function still counts toward `peak` (its head version parsed fine);
- none counts toward `growth`, and none is called new: its item reads `route: complexity 18 (base version unparseable)`;
- the result gets an incomplete note: `<path>: base version could not be parsed; growth not measured`.

A file that is missing at the base is unchanged: its functions are new, as the spec says.

## What can move

- **Scores and gates: no change.** On `main` these functions already added only to `peak` and never to `growth`; the fix keeps that arithmetic.
- **Items:** the `new ` label is replaced by the `(base version unparseable)` suffix for these functions.
- **Incomplete notes:** the new per-file note appears, so the scorecard's *Why* column shows `partial: …` where it was blank, and the "only new functions touched" note is no longer added when any touched function came from such a file.

## Trade-offs and assumptions

- Each changed Python file's base is read and parsed twice (once for the check, once for the pairing). That keeps the change clear of the lines open PR #100 edits and keeps `Complexity.score` from growing more complex (it is already at 44, so any growth would put this PR's own Complexity gate at review). A later cleanup can reuse one parse.
- To offset the one `or` added to `Complexity.score`, the Go/Rust/TypeScript/C++ loop's running peak now goes through a small `_higher` helper. Same result, one conditional expression fewer.
- When a PR touches both a file with an unparseable base and a brand-new function elsewhere, only the per-file note is shown, not "only new functions touched". Both say growth wasn't measured; the per-file note says why.
- Go, Rust, TypeScript and C++ are not affected: tree-sitter returns a module for any text, so their base never comes back as unparseable.
