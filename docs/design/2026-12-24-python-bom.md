# Python files that start with a byte order mark

Status: **built**. December 24, 2026. No locked spec changes.

## Problem

`pyast.parse` handed the file's text to `ast.parse` as a `str`. A UTF-8 byte order mark (BOM, `U+FEFF`) at the start of that text is a syntax error there ("invalid non-printable character U+FEFF"), although CPython runs such a file, `ast.parse` accepts it as bytes, and ruff and mypy check it. Forge reads files with `read_text(encoding="utf-8")`, which keeps the BOM as `U+FEFF`.

So every dimension that parses Python through `pyast.parse` (directly or through `codemodel`) treated the file as unparsable. A PR that only added a BOM to a module whose function has a caller scored:

- **Breaks 30, BLOCK**: "1 break(s) with callers in this repo; not declared". The head file had no functions, so every function read as removed.
- **Complexity and Readability n/a**: "partial: …: could not be parsed".

## Fix

`pyast.parse` drops one leading `U+FEFF` before parsing, which is what CPython does when it decodes a source file. A second BOM, or one after the start, is still a syntax error, as it is for CPython. Line numbers don't change, because the BOM has no width and sits on line 1.

## What can move

For PRs that touch a Python file starting with a BOM, on base or head: Breaks, Complexity, Readability, Scope, Structure, Reusability, Risk and Maintainability now measure that file instead of skipping it or seeing no functions. A BOM-only change now reads as formatting only, so Scope counts its lines as fluff. Nothing changes for files without a BOM.

## Not changed

- `fluffgroups` (its own `_parse` and `_check`) and `mutation` call `ast.parse` directly and have the same gap. They are separate helpers; fixing them is a follow-up.
- Tree-sitter languages (Go, Rust, C++) are not affected by this change.
