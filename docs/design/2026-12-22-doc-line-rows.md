# Doc-comment checks read the row tree-sitter means

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. No finding is re-tiered; `standards.Tiers.classify` is untouched.

## Problem

`codemodel._TreeSitter.has_doc` decides whether a Go, Rust, TypeScript or C++ declaration has a doc comment by reading the line above it: `self.lines[node.start_point[0] - 1]`. `node.start_point[0]` is tree-sitter's row, and tree-sitter starts a new row only at `\n`. `self.lines` came from `text.splitlines()`, which also breaks at form feed (`\f`), vertical tab (`\v`), `\x1c`–`\x1e`, NEL (`\x85`), U+2028, U+2029 and a lone `\r`.

So one such character anywhere above a declaration shifts every later index by one. The check then reads a line higher up than the one above the declaration:

- A documented function reads as undocumented (it looks at whatever is above its doc comment).
- An undocumented function can borrow the doc comment of the declaration above it.

Real files hit this: GNU-style C and C++ sources put a form feed (`^L`) on its own line between sections, and U+2028 turns up in TypeScript strings and comments pasted from the web.

Same class of bug as #138 (fallback syntax errors quoting the wrong line).

## Fix

`self.lines = text.split("\n")`, so line *n* of the table is tree-sitter's row *n*. A Windows `\r\n` line keeps its `\r`, which the existing `.strip()` removes. The table always has one more entry than there are `\n`s, so every row tree-sitter reports is in range.

`comment_lines`, `tokens` and function spans already use tree-sitter's rows directly and were right; `has_doc` was the only reader of the split table.

## What can move

Only Go, Rust, TypeScript and C++ files that contain one of the characters above, and only declarations below it:

| Where | Output |
|---|---|
| Maintainability | `docs` signal: "N of M new public symbols" documented, and its "has no doc comment" items |
| Reusability | `shared_api` signal: new public functions documented and tested, and its "has no doc comment" items |
| Readability | `explained` signal: complex functions explained by a doc comment |

Python goes through `pyast` and is unaffected. The repo's gate (`review_below`) reads Compliance, which doesn't use `has_doc`; a gate moves only where a policy sets a threshold on one of the three dimensions above.

## Tests

`tests/test_codemodel_doc_rows.py` builds `_TreeSitter` with a stand-in parser (the grammar wheels aren't needed: `has_doc` reads only the line table) and checks, for each extra break character, that a declaration under its doc comment is documented and the next one isn't. It also covers a `^L` page-break line, U+2028 inside a Go comment, and CRLF with a Rust attribute line in between. All but the CRLF case fail on `main`.

## Trade-offs and assumptions

- Assumes tree-sitter counts rows at `\n` only (its lexer advances the row on `\n`), for every grammar Forge pins.
- A file with classic-Mac lone `\r` line endings is one row to tree-sitter; Forge now agrees with tree-sitter rather than with an editor that shows several lines. Line numbers in findings were already tree-sitter's.
