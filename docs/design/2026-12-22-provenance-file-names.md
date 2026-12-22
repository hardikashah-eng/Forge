# Provenance: read file names the way git writes them

December 22, 2026. A bug fix; no spec under `spec/scoring/` changes.

## The bug

Provenance (`forge score --provenance`, the `provenance_report` MCP tool) finds the lines a PR adds by reading `git diff -U0`, then traces each one with `git blame --porcelain`. It read file names from both outputs as plain text, but git doesn't always print them plainly:

- A name with a space gets a tab after it on the `---`/`+++` lines, so GNU patch can tell where it ends: `+++ b/my notes.py<TAB>`. Provenance kept the tab, so `git blame -- "my notes.py<TAB>"` failed and the whole `forge score --provenance` run (or the MCP call) ended in a `CalledProcessError` traceback.
- A name with a double quote, a backslash or a control character, or (with git's default `core.quotePath=true`) a non-ASCII character, is C-quoted: `+++ "b/caf\303\251.py"`. That doesn't start with `+++ b/`, so the file's added lines were silently left out of the counts and the table. Blame's `filename` line is quoted the same way, so even once the file was counted, a record made at an earlier commit could never be looked up.
- Under `-U0` an added line whose text starts with `++ ` is printed as `+++ …`, which the parser took for the next file's header. The rest of that file's added lines were dropped, or, for `++ b/x`, attributed to a file `x` whose blame then failed.

## The fix

All in `src/forge/provenance.py`:

- `_added_lines` reads `+++` only in a file's header, between its `diff --git` line and its first `@@`; inside a hunk every added line starts with `+` and is content.
- It drops the one tab git adds after a name with a space. A real name ending in a tab is always quoted, so this never eats part of a name.
- New private `_git_path` undoes git's C quoting (`\a \b \t \n \v \f \r \" \\` and three-digit octal bytes, decoded as UTF-8 with `surrogateescape` so a non-UTF-8 name still reaches `git blame` byte for byte). The diff parser and `_parse_blame` both use it.

## What can move

Only Provenance, which is shown on the scorecard and never scored or fingerprinted:

- PRs that add lines to a file with a space in its name now get a Provenance section instead of a crash.
- Files with quoted names now appear in the table and the totals, and records made at earlier commits are found for them.
- Files with an added line starting `++ ` count all of their added lines.

No score, gate, verdict or fingerprint changes.

## Trade-offs and assumptions

- `_git_path` handles every escape git's `quote_c_style` writes; anything else between quotes is kept as given.
- It works with or without `core.quotePath`, so it doesn't depend on #74 (which pins `core.quotePath=false` for Provenance's diff) and stays correct after it: with the pin, names with quotes, backslashes or control characters are still quoted, and blame isn't pinned.
- The diff is still split with `str.splitlines()`, which also breaks on form feeds and a few Unicode separators inside a line. That can split one content line in two but no longer creates a false header, since `+++` is only read in a header.
