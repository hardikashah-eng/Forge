# Forge Lite: a zero-config start

Forge Lite is the check a team can turn on in five minutes. It scores the two things that need
no set-up, on every pull request:

| Dimension | What it catches | Needs |
|---|---|---|
| Compliance | new lint, type, format failures (pinned tools, only failures the PR introduces); **test integrity**: tests removed, skipped, weakened, made trivial or added with no assertions; **test bypass and gate tampering**: CI test steps switched off, coverage thresholds lowered | nothing: read from the diff |
| Scope | how much the PR touches compared with the task | nothing |

Risk (needs a reviewed risk profile), the trusted test run (needs a sandbox user), Security (needs
scanner SARIF) and the other scores are left out. What gates follows [default-gates.md](default-gates.md):
Scope is informational by default, so Lite holds a PR only on Compliance.

## Set it up

```bash
pip install "git+https://github.com/hardikashah-eng/forge"
forge init                       # shadow mode: posts scorecards, never fails the check
forge init --enforce             # or fail the check at BLOCK from day one
forge init --forge-ref <sha>     # pin a specific Forge commit (default: the tip of main)
```

`forge init` writes two files and refuses to overwrite either (`--force` to replace them):

- `.github/workflows/forge.yml`, ten lines that call Forge's reusable workflow
  [`lite.yml`](../.github/workflows/lite.yml) pinned to one commit. Nothing is copied from this
  repository, so there is nothing to keep in sync: upgrading is changing one SHA (it appears
  twice: the `uses:` ref and the `forge-ref` the workflow installs).
- `.forge/policy.yaml`, `gate.mode: shadow` (or `enforce`). Everything else uses Forge's defaults.

The policy is read from the target branch, so a PR can't loosen its own check. To score from the
command line instead: `forge score --lite --base origin/main`.

## What Lite doesn't protect against

Lite runs on `pull_request`, from the pull request's own workflow file. That is fine for a team's
own branches and for showing scorecards, but a pull request can edit or delete the workflow that
judges it. It also never runs tests, so a change that breaks behaviour without touching a test
passes Lite. For enforcement:

1. Move to the full gate: `forge-request.yml` + `forge-gate.yml` (`workflow_run`, runs from the
   default branch, runs the target branch's tests against the PR as an unprivileged user). See
   [trust-model.md](trust-model.md).
2. Make **Forge compliance gate** a required check, and own `.github/` and `.forge/` in CODEOWNERS.
   `forge doctor` checks both.

Fork pull requests get a read-only token, so Lite skips the comment for them and the result is in
the run summary.

## Trade-offs

- **Fast start over trust.** Lite gives up the trusted trigger and the test run to need no
  set-up. A team that enforces with Lite should know a PR can switch it off.
- **Pinned by SHA, not a tag.** Safer against a moved tag, but upgrades are manual (Dependabot
  can bump the `uses:` line; keep `forge-ref` equal to it).
- **Network at init.** `forge init` reads the tip of Forge's `main` with `git ls-remote` unless
  `--forge-ref` is given.
