# Fluff groups: how added code is split for the removal test

The fluff measure ([design](design/fluff.md)) takes each group of a PR's added code out and asks whether the repo's checks still pass. This page describes how the groups are built (backlog FRG-06b). Building them parses the base and head trees and nothing else: it runs no PR code, changes no score and gates nothing.

```bash
forge fluff-groups --base origin/main --head HEAD            # Markdown table on stdout
forge fluff-groups --base origin/main --json groups.json     # and the groups as JSON
```

## The groups

Groups are built from the syntax tree, never from raw hunks, in this order:

| Kind | What it holds |
|---|---|
| `new-unit` | A new function, method or class: its decorators, its body, any new units nested inside it, and every added statement that names it (calls, `from mod import name`, `mod.name`, `obj.method`). Call sites in other files count when that file imports the unit's module. |
| `renamed-unit` | The same for a unit whose name is new but whose body is unchanged. Taking it out puts the old name back in the definition and at every call site. |
| `edit` | The other added lines inside one existing function: the innermost function that contains them. |
| `module` | The other added lines of one file, outside any function (imports, constants, class attributes). |

Details that keep a group removable:

- **Whole statements.** A call site brings its whole statement, so a call spread over several lines stays together. If the statement sits in a block that is entirely new (a new `if __name__ == "__main__":` around the call), the block comes too. When only a compound statement's header changed (`if helper(x):`), only the header does. A decorator brings only its own lines.
- **Blank and comment lines** go with the nearest code line of the same hunk (the next one, else the one before).
- **Modified lines.** A hunk that replaces base lines is taken out as a whole, so its lines always end up in one group; groups it would split are merged.
- **Shared lines.** A line that names two new units merges their groups.
- **Calls between new units.** A new unit that calls another new unit stays its own group and lists the other's id in `uses`, so the removal test can try the caller first.

Groups are sorted by path, then first line. A group's id hashes the units and functions it holds, not line numbers, so it survives a push that only moves code.

## Taking a group out

Taking a group out *reverts* it: its added lines are dropped and the base lines that its modified hunks replaced are put back (`restored` counts them). `fluffgroups.without(changes, group)` returns each touched file in that state; the removal test (FRG-06d) builds and tests exactly that tree.

Every group is checked when it is built: each file it touches must still parse with the group taken out. A group that doesn't is kept, marked `removal: does-not-parse` with the parser's message, and listed under the table. It is never dropped, so the removal test can count it as "can't be taken out" rather than lose it.

## What isn't grouped

Listed under `not_grouped`, with the reason:

- test files, trusted test paths and test-runner config: they are the removal test's oracle and never fluff;
- code in other languages (Go, Rust, TypeScript, C++): not grouped yet;
- Python files that don't parse at the head or at the base, and `.pyi` stubs.

Files that only delete lines have no added code and no groups. Non-code files are ignored.

## The JSON

`FluffGroups` in `src/forge/fluffgroups.py`: `groups` (id, kind, path, start, units, renamed_from, lines and call_sites per file, restored, code_lines, uses, removal, removal_errors), `not_grouped`, the base and head revisions, the Python version whose `ast` built it, and a SHA-256 `fingerprint` of all of it.

## Limits

- Names are matched by text: a new unit named `get` also claims an added line that calls some other object's `.get()`. The over-claim only makes that group larger; it never splits a statement.
- Cross-file call sites are found through imports of the unit's module, not through re-exports or `importlib`.
- A `module` group of a new file usually holds the imports its new units need. Taking it out still parses, but won't build; FRG-06d's build check reports that, and the groups record no `uses` edge for it yet.
