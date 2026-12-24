# MCP tools say why a call failed on its input

Status: **built** (bug fix). December 24, 2026. No locked spec, score, gate or fingerprint changes.

## The problem

The MCP SDK Forge uses (`mcp` 2.3) treats every exception a tool raises, other than its own `ToolError`, as a crash. The agent gets an error result whose whole text is `Error executing tool <name>`; the reason goes only to the server's log.

Most of Forge's tool failures aren't crashes. They come from what the agent passed, and the agent can fix them if it's told what went wrong. On `main` it isn't:

| Call | What went wrong | What the agent saw |
|---|---|---|
| `score_pr(base="mian")` | `GitError`: the revision doesn't resolve | `Error executing tool score_pr` |
| `check_tests(repo_path=<not a repo>)` | `GitError`: not a git repository | `Error executing tool check_tests` |
| `score_pr(test_evidence_path=<missing>)` | `FileNotFoundError` | `Error executing tool score_pr` |
| `list_standards(language="klingon")` | `FileNotFoundError` for the standards file | `Error executing tool list_standards` |
| `check_agent(registry_path=<not a registry>)` | `RegistryError` | `Error executing tool check_agent` |
| `qualify_agent(suite_path=<missing>)` | `SuiteError` | `Error executing tool qualify_agent` |
| `score_change_set(members=[{"name": "api"}])` | pydantic `ValidationError` (no `repo`) | `Error executing tool score_change_set` |

The server's instructions tell agents to call `check_tests`, `score_pr` and `explain_score` before opening a PR. A typo in a branch name left the agent with nothing to correct.

Arguments of the wrong type were already reported in full: the SDK validates them before the tool runs and raises a `ToolError` itself.

## The fix

- New module `src/forge/mcp_errors.py`. `ForgeServer` subclasses `MCPServer` and overrides the public `call_tool`. When the SDK raises `UnexpectedToolError` and its `__cause__` is an input error, it raises a plain `ToolError` instead: `Error executing tool <name>: <ExceptionType>: <message>`, chained from the cause. The SDK returns a `ToolError`'s text to the agent and logs it at INFO without a traceback. Forge logs the traceback at DEBUG.
- Input errors (`INPUT_ERRORS`): `GitError`, `SpecError`, `OSError` and `ValueError`. `ValueError` covers JSON and pydantic validation errors and Forge's `SuiteError` and `RegistryError`.
- Any other exception (`KeyError`, `TypeError`, `AttributeError`…) is still a crash. Its text stays hidden, as the SDK intends.
- `mcp_server.py` changes two lines: one import, and `server` is a `ForgeServer`. Tools in `forge/mcp_tools/` register on the same server, so they're covered too.

## What can change

- Only the text of MCP error results for these exception types. A failed call is still an error result (`is_error: true`). No call that failed now succeeds, and none that succeeded now fails.
- No CLI output, score, gate, fingerprint or posted comment changes.

## Trade-offs and assumptions

- **Showing the message.** The SDK hides crash text so an exception can't leak a server's internals to a remote client. Forge's server runs over stdio on the agent's own machine. It reads the repo and files the agent named, and these messages hold paths, revisions and git's stderr, all of which the agent can already read. The tools take no credentials, so none can be in these messages.
- **`ValueError` is broad.** A `ValueError` from a bug in Forge would now be shown too, and its traceback goes to the DEBUG log instead of ERROR. The result is still an error either way. Naming each Forge error class would miss the validation and decoding errors that are most of the cases above.
- **Not covered:** YAML parse errors (`yaml.YAMLError` isn't a `ValueError`) from a malformed policy, standards or registry file are still hidden. Naming them would mean importing `yaml` here, for which the environment has no type stubs. Open PR #103 wraps policy and standards YAML errors in `ConfigError`, a `ValueError`, so once it merges those are named here with no further change; registry YAML errors would still be hidden.
- **Relies on `UnexpectedToolError.__cause__`** being the original exception, as the SDK's 2.x docs state (the dependency is pinned `mcp>=2.3,<3`).

## Tests

`tests/test_mcp_errors.py`, 9 cases. Run against `main`'s `mcp_server.py` (with the new module present, since on `main` itself the file doesn't import), seven fail: six call tools through an in-process MCP client (and `call_tool`) and get `Error executing tool <name>` with no reason, and one checks that the server is a `ForgeServer`. Two pass on `main` too: a crash (`KeyError`) still shows only `Error executing tool score_pr`, and a unit test of `input_error`.
