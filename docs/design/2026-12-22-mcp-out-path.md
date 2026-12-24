# MCP tools write `out_path` in the repo

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. Scores, gates, fingerprints and the evidence files' contents are unchanged; what changes is where three MCP tools write the file they are asked to write and the path they return.

## Problem

`run_tests`, `coverage_map` and `mutation_report` take a `repo_path` and an optional `out_path`. They wrote `Path(out_path)` as given, so a relative path was taken from the MCP server's working directory, which is wherever the agent's host started the server: often not the repo, sometimes `/`. They then returned `out_path` unchanged as `evidence_path`.

Reproduced on `main`: with the server's working directory outside the repo, `run_tests(repo, base, head, out_path="evidence.json")` returned `"evidence.json"` and wrote it in the server's directory; `repo/evidence.json` did not exist. An agent that looks in the repo finds nothing, and one that runs several repos through one server gets their evidence files in one place, overwriting each other. Where that directory isn't writable, the write fails after the whole test run.

## Fix

A small module, `forge.outpath`, with one function, `resolve(repo_path, out_path)`:

- a relative `out_path` is taken from `repo_path` (resolved to an absolute path);
- an absolute path, or one starting with `~`, is used as given.

The three tools write to that path and return it, absolute, as `evidence_path`, so an agent can pass it straight back to `score_pr` / `check_compliance` (`test_evidence_path`), `forge score --mutation-evidence` or `forge mutate --coverage-map`, whatever directory those run from.

## Decisions

- **No refusal of paths outside the repo.** A relative path with `..` that climbs out of the repo is allowed: the caller can name the same place with an absolute path, so refusing it would protect nothing and would break callers that keep evidence next to the repo.
- **Parent directories aren't created.** As before, the directory must exist; creating it is a separate behaviour change.
- **`qualify_agent` is unchanged.** It has no `repo_path`, so there is no repo to resolve against; its `out_path` stays relative to the server.
- **Inputs are unchanged.** `test_evidence_path`, `sarif_paths` and other paths a tool reads are still taken from the server's directory. Moving them too would edit `score_pr`'s body, which open PRs rewrite; the absolute `evidence_path` already makes the round trip safe. Resolving inputs against the repo is a follow-up once those PRs merge.

## What could change for callers

- A caller that passed a relative `out_path` and then looked for the file in the server's directory now finds it in the repo instead. Where the server runs from the repo (the usual case for Claude Code), nothing moves.
- `evidence_path` is now absolute, not the string the caller passed. It is `null` when no `out_path` was given, as before.
- A caller that passed the same relative string to `run_tests` and then to `score_pr` with a server running outside the repo would now have `score_pr` look in the server's directory. Pass the returned `evidence_path` instead.

## Tests

`tests/test_mcp_out_path.py`, with the server's working directory set outside the repo: a relative `out_path` lands in the repo and the returned path is absolute and loads (all three tools); an absolute path is used as given; no `out_path` writes nothing. The three tool tests fail on `main`.
