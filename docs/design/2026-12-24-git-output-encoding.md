# Git output that isn't UTF-8 no longer stops scoring

Status: **built** (bug fix). December 24, 2026.

No locked spec changes. No formula, threshold or gate rule changes. What changes is that a few repositories that used to crash `forge score` now get a scorecard.

## Problem

`Context.git()` is how dimensions run read-only git commands: Risk's file history (`git log --format=%ct%x09%s`), Scope's trailers and size history, custom dimensions' commit subjects and bodies, and the fluff grouping's `git diff -U0`. It decoded git's output with Python's strict text mode. Git passes bytes through unchanged, so one byte that isn't UTF-8 raised `UnicodeDecodeError` and ended the whole run with a traceback:

- **Old commit messages.** `git commit` re-encodes a Latin-1 message, but history imported with fast-import (from SVN, CVS or an old git) keeps the raw bytes. Every PR that touched a file with such a commit in its history crashed Risk, and so the scorecard.
- **Source files in another encoding.** A Python file with `# -*- coding: latin-1 -*-`, or a C++ file with a Latin-1 comment, crashed `forge fluff-groups` on its `-U0` diff.

With no scorecard, `forge post` reports "could not score" (an error status), so the PR is never passed by mistake; it just can't be scored at all.

## Change

`Context.git()` reads output as UTF-8 whatever the locale, with undecodable bytes replaced by U+FFFD. Hunk headers, SHAs, timestamps and quoted paths are ASCII, so nothing a dimension parses changes; only the bytes that used to crash now read as a replacement character in a commit subject or a diff line.

`Context.line_changes()` has the same strict decoding for file contents. Open PR #74 (pinned diff options) already replaces that call with `gitdiff.patch`, which decodes the same way, so this change leaves it alone to avoid a conflict. Until #74 merges, a changed file that isn't UTF-8 still stops scoring through that path.

## What could move

- Runs that crashed now finish: their Risk, Scope, custom dimensions and fluff groups get values, and the gate gets a verdict.
- On a machine whose locale isn't UTF-8 (Python's text mode used the locale's encoding), non-ASCII commit subjects are now read as UTF-8, as git stores them. That can change an item message or a bug-fix pattern match there, and so the fingerprint. On UTF-8 machines (every CI image we know of) output for valid UTF-8 is identical.

## Trade-offs and assumptions

- Replacing bytes, rather than guessing Latin-1, keeps the reading deterministic and locale-free. A bug-fix keyword written with non-UTF-8 letters won't match; ASCII keywords still do.
- Assumes git stores messages as UTF-8 or raw bytes; commits with an `encoding` header are re-encoded to UTF-8 by git itself before we read them.

## Tests

`tests/test_git_output_encoding.py`: Risk over history with a Latin-1 commit message, fluff groups over a Latin-1 source file, and `Context.git()` on a raw Latin-1 subject. All three fail on `main` with `UnicodeDecodeError` and pass with the change.
