# Scoring specs (locked)

Each file in `spec/scoring/` is the **single definition** of how one scorecard dimension is calculated: YAML front matter that the scorer reads (signals, anchors, weights, gates), followed by the explanation in plain language. The documentation and the implementation can't drift apart, because they're the same file.

## These files can't be modified

Once a spec file is on `main`, nobody (no agent, and no human in an ordinary PR) can change it:

1. **Hash pin.** Each dimension's code pins the SHA-256 of its spec file. If a single byte differs, the dimension refuses to score and the gate fails closed.
2. **Append-only guard.** The Forge gate runs `forge spec verify` from `main` on every PR. It fails if the PR edits or deletes any spec file that already exists on `main`. The gate runs on `pull_request_target`, so the PR can't switch it off.
3. **Code owners.** `spec/` and `src/forge/` need the owner's review.
4. **Fingerprint.** Every scorecard records the path, version and hash of each spec it used, so any past score can be re-derived and checked.

## Changing a formula

Write a new version next to the old one, for example `scoring/complexity.v2.md`. Point the dimension's code at it, with its new hash, in the same PR. The old version stays, so scores made under it can still be explained. The change goes through code-owner review, and the scorecard shows which version scored each PR.

## Common recipe

Most dimensions use the same steps:

```text
norm(x, good, bad) = clamp( (x − bad) / (good − bad), 0, 1 )      1 = good anchor, 0 = bad anchor

higher-is-better:  score = 100 × Σ wᵢ·nᵢ       / Σ wᵢ     (over measured signals)
lower-is-better:   score = 100 × Σ wᵢ·(1 − nᵢ) / Σ wᵢ
```

- Arithmetic is exact, using rational numbers. Rounding happens once, at the end, half up.
- A signal that can't be measured is dropped and the other weights are rescaled; the result is marked partial. If more than half of a dimension's weight is missing, the score is `n/a`.
- Each signal's contribution in points is reported, so every score can be explained line by line (`forge explain`).

Repos can tighten or loosen a dimension's **gate thresholds** in `.forge/policy.yaml` (`dimensions: {<id>: {gates: {...}}}`), or turn a dimension off. They can't change its formula.
