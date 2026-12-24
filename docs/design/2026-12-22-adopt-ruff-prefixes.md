# propose-standards: ruff prefixes stop at the linter's name

## Problem

`forge propose-standards` (`src/forge/adopt.py`) judges every code a repo's ruff config
switches off or leaves out of `select`. It read ruff codes as plain string prefixes, so a
code from one linter matched another linter that shares its first letters:

- `ignore = ["SIM108"]`, `["BLE001"]` or `["FBT003"]` was marked `review`, "would switch
  off a defect-tier check", because `S`, `B` and `F` are Forge's defect families. Forge
  doesn't run flake8-simplify, flake8-blind-except or flake8-boolean-trap at all.
- `ignore = ["ERA001"]`, `["EM101"]` or `["ISC001"]` was marked `adopted` and written into
  the proposed `checks.lint.ignore`, because `E` and `I` are Forge families. The codes do
  nothing there; they only add noise to the file a person reviews and saves.
- `select = ["E", "FBT", "B", "I", "UP", "S"]` drops pyflakes entirely, but `FBT` started
  with `F`, so the proposal said "selects everything Forge runs" and the reviewer was never
  told the repo runs no pyflakes check.

## Change

One private helper, `_ruff_reaches(prefix, other)`, reads a ruff prefix the way ruff does: it
reaches `other` only if the next character after the prefix isn't a letter (`E` reaches
`E501` and `E7`, not `ERA001`). Pylint's `PL` is the exception: its codes carry a category
letter (`PLR0913`). The empty prefix (from `ALL`) reaches everything.

`_covers`, `_overlaps`, `loosened_tier` and `_uncovered_ruff` use it for ruff's `prefix`
semantics. A ruff code's tier is the longest tier prefix that reaches it, so `FBT003` no
longer takes `F`'s defect tier. Glob (clang-tidy) and exact (ESLint, go vet, clippy) codes
keep their old matching.

## What can change

Only `forge propose-standards` output (CLI, `--json`, the MCP tool) for Python: statuses,
notes and the proposed `checks.lint.ignore`. No score, gate or posted scorecard reads this
code; a proposal takes effect only after a person saves it.

## Not changed

`standards.Tiers.classify`, which Compliance uses to tier live findings, still matches plain
prefixes. A repo whose override selects `SIM` would see `SIM` findings tiered as `S`
(defect). Changing that moves Compliance scores and touches what the locked spec's "longest
code prefix wins" means, so it belongs in its own PR.
