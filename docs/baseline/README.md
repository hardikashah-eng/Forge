# Baseline on public projects

Forge's Compliance score was replayed on recent merged PRs from five well-maintained Python projects: pallets/flask, pallets/click, psf/requests, encode/httpx and Textualize/rich. Merged PRs from projects like these are mostly sound, so a well-calibrated scorer should pass most of them. Each PR was scored **3 times** to check that scores and rankings are reproducible.

Reproduce with:

```bash
forge baseline https://github.com/pallets/flask https://github.com/pallets/click \
  https://github.com/psf/requests https://github.com/encode/httpx \
  https://github.com/Textualize/rich --count 12 --runs 3 --out docs/baseline
```

## Reproducibility: 100%

| Run | PRs | Scorings | Identical fingerprints on every scoring |
|---|---|---|---|
| Run 1 (before calibration) | 75 | 225 | **75/75** |
| Run 2 (after calibration) | 60 | 180 | **60/60** |

Every PR got the same fingerprint, score and gate on each of its runs, so the ranking within each project was identical across runs.

## Calibration: before and after

Run 1 used the first engine: no tiers, no caps, strict typing rules applied to test files, and every repeat of a finding at full cost. It took the last 15 first-parent commits, so many of its PRs were docs or CI-only. Run 2 uses the calibrated engine and only PRs that change Python code.

| Project | Run 1: pass / review (median) | Run 2: pass / review (median) |
|---|---|---|
| encode/httpx | 15 / 0 (100) | 12 / 0 (100) |
| pallets/flask | 13 / 2 (100) | 10 / 2 (100) |
| psf/requests | 15 / 0 (all docs/CI, n/a) | 10 / 2 (100) |
| Textualize/rich | 13 / 2 (85) | 10 / 2 (95) |
| pallets/click | 4 / 11 (0) | 2 / 10 (65) |

Changes between the runs:

1. **Tiers and caps.** Cosmetic findings are capped at 5 points and hygiene findings at 15. A 2,500-line typing update in rich had 114 long lines; it went from 10 to 30.
2. **Typing convention for tests.** Missing annotations in tests are hygiene, and the "type every public function" rule no longer applies to test files. click #3896 went from 20 (review) to 85 (pass).
3. **Repeats.** After 3 findings of the same code, each more costs 1 point. click #3866 had 59 findings of one code; it went from 0 to 65.
4. **Test integrity capped at 40 points**, with the review gate kept. click "Remove deprecations 9.0" deletes 6 tests and still goes to review, now at 35 instead of 0.
5. **Weakened tests cost 10 points**, not 20. flask "werkzeug 3.2 compat" replaced two assertions with a more specific `pytest.raises`, and still goes to review, at 90.

## What the baseline says still needs work

- **Adopt each project's own type-checking setup.** click accounts for 10 of the 16 remaining reviews. Its tests are deliberately untyped, and mypy `--strict` (Forge's default) reports `no-redef` and `no-untyped-def` that click's own CI doesn't check. `propose_standards` must start from the repo's existing mypy and ruff configuration (roadmap days 16–30). Until then, Forge's defaults are stricter than most projects.
- **The score still tracks PR size.** Spearman's ρ between score and lines changed is −0.15 to −0.80. Some of that is legitimate, since big changes are riskier, but Forge has to beat a plain size baseline at predicting reverts and follow-up fixes before its weights mean anything (roadmap days 61–75).
- **Missing dependencies.** The scoring environment has none of the project's dependencies installed. Imports Forge can't see are reported as incomplete evidence rather than penalized. Some `attr-defined` findings in requests may still be artifacts of this.
- **Weakened-assertion detection** counts assertions. A test that swaps a broad check for a more specific one can look weaker (flask, werkzeug compat). It stays a review signal, not a heavy penalty.
- **Sample size.** 60 code PRs is a first look, not validation. The target is at least 1,000 PRs, labelled with reverts and follow-up fixes.

Full tables: [run 1](run1-before-calibration.md) ([CSV](run1-before-calibration.csv)), [run 2](run2-after-calibration.md) ([CSV](run2-after-calibration.csv)).
