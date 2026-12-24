# Banned-import findings on the import statement

Status: built. December 24, 2026.

## Problem

`rulecheck` turns a `banned_imports` / `banned_includes` rule into findings. It took each finding's line from the first line of the file whose text contained the module name. That line, and the snippet read from it, were wrong whenever anything above the import named the module:

- a docstring or comment such as `"""Reads the cache (pickle format)."""` above `import pickle` put the finding on the docstring;
- `from subprocess import run` produced two findings: `imports subprocess` on line 1 and `imports subprocess.run` on line 0 with an empty snippet (the text `subprocess.run` appears nowhere);
- a second `import pickle` later in the file was reported on the first one's line.

A finding's snippet is part of `Finding.key()`, which matches head findings against base findings. So a PR that only added or edited a comment naming a module the base already imported turned that old import into a **new** finding. With a `block` rule that blocks the PR; with `error` it is a new Compliance defect.

## Change

- **Python**: the import statements come from the syntax tree. Each `import` / `from … import` statement is one hit, on its own line, named after the shortest banned module it imports (`from subprocess import Popen, run` is one `imports subprocess`; `from os import path` under a ban on `os.path` is `imports os.path`). The modules a statement imports are computed with `pyast.imports`, the same function the code model uses, so relative imports resolve the same way.
- **Other languages**: the line is the first one holding the import that also holds a code token (the code model's tokens leave out comments), so a comment line is skipped but `import "unsafe" // why` still counts. When no such line exists (no tokens), it falls back to the old first-mention line.
- Which imports are banned, and the prefix rules, are unchanged.

## What can move

- Compliance: banned-import findings' line and snippet. Existing imports no longer show up as new when a nearby comment or docstring changes; a Python `from` import produces one finding instead of one for the module plus one per imported name, so rule penalty counts for those statements drop.
- Scorecards, SARIF and PR comments show the right line for these findings.
- No change to tiers, gates or which modules are banned.

## Trade-offs and limits

- Python dedupes per statement; other languages still report each banned import name separately (the code model doesn't record statement lines for them, and `codemodel.py` is left alone).
- Non-Python lines are still found by text, now limited to code lines: a string literal in code that names the module before the import would still win. Imports come first in Go, TypeScript, Rust and C++, so this is rare.
- Angle-bracket C++ includes still don't match a directory ban (`<openssl/ssl.h>` under `openssl`); that is a separate question of what a ban means and isn't changed here.
