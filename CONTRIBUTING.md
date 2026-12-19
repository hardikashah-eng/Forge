# Contributing

Several PRs are usually open at once, from people, agents and the nightly build. These rules keep them from editing the same lines, so they merge in any order without conflicts.

## Where new things go

| You're adding | Put it in | Don't edit |
|---|---|---|
| A dimension | a new module in `src/forge/dimensions/` and a new spec file `spec/scoring/<id>.v1.md` (both discovered) | other dimensions, `scorecard.py` |
| A CLI command, or an option on `forge score` / `forge post` | a new module in `src/forge/commands/` using its hooks (`add_parsers`, `run`, `add_score_options`, `before_score`, `score_extras`, `add_post_options`, `post_note`) | `src/forge/cli.py` |
| An MCP tool | a new module in `src/forge/mcp_tools/` with `TOOLS` and `register(server)`; the tool-list test picks it up | `src/forge/mcp_server.py`, `tests/test_mcp.py` |
| A platform adapter (Bitbucket, GitLab…) | its own module, e.g. `src/forge/gitlab.py` | `github.py` |
| Tests | a new `tests/test_<feature>.py` | other features' test files |
| Docs | a new `docs/<feature>.md` | other features' docs |

If a shared file really must change (a new hook, a bug fix), do it in a small PR of its own and say "Merge #N first" in the PRs that need it.

## Status in the README

- Change only **your roadmap step's paragraph** under *By roadmap step*. Paragraphs are separated by headings, so two PRs for different steps never touch adjacent lines.
- Write the paragraph as it will read **after your PR merges** (what's on `main` then). Don't list PRs that are in review; GitHub's open-PR list does that.
- Don't add rows to *Working on `main`*. That table holds the foundations; a step graduates there in a small docs PR once it's complete.
- Don't edit `docs/roadmap.md`'s table for status. Change it only to change the plan, in a PR of its own.
- MCP tools in *Getting started* are one per row in alphabetical order: add your row at its alphabetical position. Don't keep counts ("16 tools") anywhere; counts change in every PR.

## Before you open a PR

`ruff check`, `ruff format --check`, `mypy src tests` and `pytest` must pass. PRs go against `main` as drafts. A change to how tests run or to the gate workflows needs a `Forge-Test-Change: <reason>` trailer in the **last paragraph** of the commit message (git only reads trailers there).
