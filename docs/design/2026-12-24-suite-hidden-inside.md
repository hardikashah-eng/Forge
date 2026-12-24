# A suite's hidden files stay inside the suite

Status: **built**. December 24, 2026.

## Problem

A suite pins what it judges with `Suite.fingerprint`: a SHA-256 over every file under `suites/<name>.v<N>/`. `qualify` writes it into `report.json`, and the registry pins the report and the suite by it. `forge suite verify` also locks every file under `suites/` once merged.

`suite.load` only checked that each `hidden[].source` named a file (`(directory / source).is_file()`). It never checked that the file was inside the suite directory, and `qualify` copies whatever `suite.resolve(source)` names. So a hidden check could sit outside the fingerprint:

- `source: ../elsewhere/test_x.py` or an absolute path loaded, and the check could be edited later without changing the suite's fingerprint (reproduced on `main`: same fingerprint before and after editing the file).
- `source: linked/test_x.py`, where `linked` is a folder link inside the suite pointing out, did the same: `rglob` does not descend into linked folders, so the fingerprint skipped it.
- A file link pointing out was hashed at load time, but sits outside the locked `suites/` tree.

Two qualification reports could then carry the same suite fingerprint while judging with different hidden checks.

## Fix

`load` now refuses a hidden source whose resolved path (links and `..` followed) is not inside the resolved suite directory, with `SuiteError("<case>: hidden file <source> is not inside <name>.v<N>/")`, before the existing "missing" check. A link loop is refused the same way instead of raising from `Path.resolve`.

This matches the judge-side rule in open PR #171 (`_place_hidden` refuses a `target` that is absolute or holds `..`): #171 keeps the hidden file's destination inside the judge folder; this keeps its source inside the suite. The two touch different files (`qualify.py` there, `suite.py` here).

## What can change

- `forge agent qualify`, `forge suite show`, the check at the end of `forge suite mine` and the `qualify` MCP tool: a suite with a hidden source outside its directory now fails to load with `SuiteError` instead of running. Suites written by `forge suite mine` and the bundled `example.v1` keep every hidden file under `hidden/`, so they load as before.
- Scorecard dimensions, gate levels and `forge score` output don't change.

## Trade-offs and assumptions

- **Resolved path, not text.** `hidden/../hidden/x.py` and a link to another file in the suite still load; only paths that end up outside are refused. A file link pointing outside is refused even though its bytes are hashed, because it is outside the locked tree and the rule stays one sentence.
- **Tightening only.** No suite that loaded with every hidden file inside its directory is affected.
- **No race handling.** The file is checked at load and read at judge time, as before.

## Follow-ups

- `case.repo` may also name a bundle outside the suite. The case's `base` commit pins what the agent starts from, so that is left as it is.
