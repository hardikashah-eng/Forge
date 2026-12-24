# Fallback syntax errors: report the first one, on the right line

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. No scoring weights, tiers or gate rules change. What changes is which
syntax error the parser fallback reports for a file, and the source line it quotes.

## Problem

When a compiler can't run (today: the Rust runner without the sandbox), Forge reports syntax
errors from the code model's tree-sitter parser through `runners/common.syntax_findings`. It
reports one error per file and stops. Two things were wrong:

1. **It reported the last error, not the first.** The walk pushed a node's children on a stack
   and popped the last one, so it went down the rightmost branch first. With two broken
   functions in a file, the finding pointed at the second one.
2. **The snippet could come from the wrong line.** tree-sitter counts rows only at `\n`. The
   snippet came from `str.splitlines()`, which also splits at form feed, vertical tab,
   `\x1c` to `\x1e`, `\x85`, U+2028 and U+2029. One of those anywhere above the error (a form
   feed in a comment, a U+2028 in a string) shifted the snippet onto an earlier line.

The snippet is part of a finding's identity (`Finding.key()` matches findings between base and
head by kind, tool, code, path, snippet and message, not by line). A wrong snippet can make a
pre-existing syntax error look new on the head, or make a new one match an unrelated base
finding and look pre-existing.

## Fix

- Push children in reverse (`stack.extend(reversed(node.children))`), so the walk is
  depth-first in source order, the same as `codemodel._TreeSitter`'s own walk.
- Take the snippet from `text.split("\n")`, which counts lines the way tree-sitter does.
  `\r\n` and lone `\r` never reach this code as row breaks: `Path.read_text` turns both into
  `\n` before parsing, and `.strip()` would drop a stray `\r` anyway.

## Tests

`tests/test_syntax_findings.py` hands `syntax_findings` a stand-in parser that returns a small
node tree (the tree-sitter wheel isn't needed). Two broken functions must give the first one's
line; a line-separator character above the error must not move the snippet; CRLF files, an
error past the end of the text and a clean tree keep working. The ordering and line-separator
tests fail on `main`.

## What could move

Only Rust files reviewed without the sandbox (`checks_need_sandbox` set for typecheck or lint)
and only files with a syntax error:

- the line and snippet of the `tree-sitter` / `syntax-error` finding for a file with two or
  more syntax errors (now the first one);
- the snippet for a file with one of the characters above before the error;
- through the snippet, whether that finding counts as new or pre-existing, and so the
  Compliance verdict on such a PR.

Scores of other dimensions, other languages' runners and every compiled path are unchanged.

## Trade-offs and assumptions

- Still one finding per file. Reporting every error would add findings and change counts; the
  first error is the one a developer fixes first, and later ones are often knock-on errors.
- Assumes the installed tree-sitter counts rows only at `\n`, which is how its lexer advances
  the row.

## Follow-ups

- `codemodel._TreeSitter.has_doc` reads the line above a declaration from `text.splitlines()`
  too, so the same characters can make it look at the wrong line when deciding whether a
  declaration is documented. Left out here to keep this change to one shared file.
