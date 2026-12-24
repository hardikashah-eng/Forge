# The composite action leaves the review threshold to the policy

Status: **built** (bug fix). December 24, 2026. No locked spec, Python code, CLI or MCP behaviour changes; only `action.yml`.

## The problem

`forge check --review-below N` replaces the policy's `gate.review_below` for that run (`open_context` copies the policy with the new value). The composite action (`action.yml`) passed `--review-below "$FORGE_REVIEW_BELOW"` on every run, and its `review-below` input defaulted to `"80"`. So a repo using the action never got the threshold its reviewed `.forge/policy.yaml` sets on the target branch:

| Policy on the target branch | Threshold the action applied on `main` |
|---|---|
| no `gate.review_below` | 80 (same as the policy default) |
| `gate.review_below: 95` | 80: scores 80 to 94 passed instead of going to review |
| `gate.review_below: 70` | 80: scores 70 to 79 went to review |

That contradicts what Forge promises in `docs/trust-model.md`: the policy comes from the trusted target branch, and a policy tightened on `main` applies to PRs already open. Reproduced on `main`: `open_context` on a repo whose policy sets `review_below: 95` gives 95 with no override and 80 with `review_below=80`, and the action's script calls `forge check ... --review-below 80` when the input is left at its default.

## The fix

- The `review-below` input defaults to `""`.
- The step passes `--review-below` only when the input isn't empty, the same way it already handles `policy-ref`.
- A workflow that sets `review-below` still overrides the policy, as before.

## What can change

- For repos that use `action.yml` and leave `review-below` unset, the Compliance gate now uses the policy's `gate.review_below`. With no `gate.review_below` in the policy, nothing changes (the policy default is 80).
- Where the policy sets a stricter threshold (above 80), more PRs go to REVIEW. Where it sets a looser one (below 80), PRs scoring between that value and 79 now PASS where they used to go to REVIEW. Either way the gate is what the repo's reviewed policy says.
- The verdict's fingerprint covers the policy, so it changes for repos whose policy sets a threshold other than 80.
- No change to `forge check`, `forge score`, `forge post`, the MCP tools or `forge-gate.yml` (which doesn't use this action).

## Trade-offs and assumptions

- **Looser policies now apply too.** Honouring the reviewed policy is the point of the fix, and the threshold lives in a file on the target branch that CODEOWNERS protects. A repo that wants to keep 80 regardless of its policy can pass `review-below: 80`.
- **An explicit input still wins over the policy.** Removing the input would break workflows that set it, and it isn't on the PR's side: the workflow file comes from the target branch.
- **No CHANGELOG or README entry**: the README doesn't document the action's inputs.

## Tests

`tests/test_action_review_below.py`, 5 cases. They read `action.yml`, run the scoring step's script with `bash --noprofile --norc -eo pipefail` (GitHub's composite shell), with the step's environment built from the input defaults, and a stand-in `forge` that records its arguments and prints a verdict. On `main` four fail: the default run passes `--review-below 80`, the input's default is `"80"`, the argument list has the extra flag, and a run that exits 1 passed it too. The fifth (an explicit `review-below: 90` is passed on once) passes on `main` as well.
