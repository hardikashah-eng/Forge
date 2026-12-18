# Forge baseline on merged PRs

Each PR was scored **3 times**. A PR is reproducible when every run gives the same fingerprint; the ranking is stable when it is identical across runs.

| Project | PRs | Reproducible | Pass | Review | Block | Median score | ρ(score, lines) |
|---|---|---|---|---|---|---|---|
| Textualize/rich | 12 | 12/12 | 10 | 2 | 0 | 95 | -0.68 |
| encode/httpx | 12 | 12/12 | 12 | 0 | 0 | 100 | -0.15 |
| pallets/click | 12 | 12/12 | 2 | 10 | 0 | 65 | -0.73 |
| pallets/flask | 12 | 12/12 | 10 | 2 | 0 | 100 | -0.69 |
| psf/requests | 12 | 12/12 | 10 | 2 | 0 | 100 | -0.80 |

## Every PR, ranked within its project

| Project | Rank | PR | Score | Gate | Defects | Hygiene | Cosmetic | Top finding codes | Lines | Title |
|---|---|---|---|---|---|---|---|---|---|---|
| Textualize/rich | 1 | 42899d8a0a96 | 100 | pass | −0 | −0 | −0 | — | 2 | typo |
| Textualize/rich | 2 | #3845 | 100 | pass | −0 | −0 | −0 | — | 16 | Merge pull request #3845 from akx/faster-ids |
| Textualize/rich | 3 | a9c4aaba7ead | 100 | pass | −0 | −0 | −0 | — | 9 | support html inline |
| Textualize/rich | 4 | #3941 | 95 | pass | −0 | −0 | −5 | UP007×3, I001×1, E501×1 | 13 | Merge pull request #3941 from SudheerKovvuru/fix-save-html-typing |
| Textualize/rich | 5 | #4070 | 95 | pass | −0 | −0 | −5 | UP035×3, UP045×2, E501×1 | 141 | Merge pull request #4070 from KRRT7/upstream/lazy-traceback-logging |
| Textualize/rich | 6 | #4079 | 95 | pass | −0 | −0 | −5 | E501×1 | 24 | Merge pull request #4079 from Textualize/inline-table-code |
| Textualize/rich | 7 | #4251 | 90 | pass | −0 | −5 | −5 | E501×8, UP006×1, B905×1 | 2672 | Merge pull request #4251 from Textualize/py315 |
| Textualize/rich | 8 | #4076 | 85 | pass | −0 | −10 | −5 | E501×1, no-untyped-def×1 | 36 | Merge pull request #4076 from Textualize/ansi-newline |
| Textualize/rich | 9 | #4252 | 85 | pass | −5 | −5 | −5 | UP006×9, UP045×3, UP007×2 | 243 | Merge pull request #4252 from Textualize/reformatpy315 |
| Textualize/rich | 10 | #4077 | 80 | pass | −10 | −10 | −0 | no-untyped-def×1, arg-type×1 | 21 | Merge pull request #4077 from Textualize/isattry |
| Textualize/rich | 11 | #4075 | 70 | review | −25 | −0 | −5 | UP007×1, attr-defined×1, F811×1 | 37 | Merge pull request #4075 from Textualize/empty-end |
| Textualize/rich | 12 | #4253 | 30 | review | −50 | −15 | −5 | E501×114, UP035×40, UP037×25 | 2504 | Merge pull request #4253 from Textualize/typing-updates |
| encode/httpx | 1 | #3426 | 100 | pass | −0 | −0 | −0 | — | 2 | Updating deprecated docstring Client() class (#3426) |
| encode/httpx | 2 | #3445 | 100 | pass | −0 | −0 | −0 | — | 4 | Version 0.28.1 (#3445) |
| encode/httpx | 3 | #3571 | 100 | pass | −0 | −0 | −0 | — | 2 | Display proxy protocol scheme on error (#3571) |
| encode/httpx | 4 | #3651 | 100 | pass | −0 | −0 | −0 | — | 20 | Upgrade Python formatter ruff (#3651) |
| encode/httpx | 5 | #3519 | 100 | pass | −0 | −0 | −0 | — | 8 | fix typo (#3519) |
| encode/httpx | 6 | #3442 | 100 | pass | −0 | −0 | −0 | — | 11 | Fix `verify=False`, `cert=...` case. (#3442) |
| encode/httpx | 7 | #3654 | 100 | pass | −0 | −0 | −0 | — | 18 | Upgrade Python type checker mypy (#3654) |
| encode/httpx | 8 | #3773 | 100 | pass | −0 | −0 | −0 | — | 5 | Adapt test_response_decode_text_using_autodetect for chardet 6.0 (#3773) |
| encode/httpx | 9 | #3832 | 100 | pass | −0 | −0 | −0 | — | 18 | Version 1.0 (#3832) |
| encode/httpx | 10 | #3871 | 100 | pass | −0 | −0 | −0 | — | 4 | Release 0.29 (#3871) |
| encode/httpx | 11 | #3699 | 95 | pass | −5 | −0 | −0 | F405×1 | 7 | Expose `FunctionAuth` in `__all__` (#3699) |
| encode/httpx | 12 | #3364 | 90 | pass | −0 | −10 | −0 | no-untyped-def×1 | 14 | Add test for request params behavior changes (#3364) (#3440) |
| pallets/click | 1 | #3921 | 90 | pass | −0 | −10 | −0 | no-untyped-def×1 | 42 | Python 3.11 cleanups (#3921) |
| pallets/click | 2 | #3896 | 85 | pass | −0 | −15 | −0 | no-untyped-def×8 | 218 | Add `context_settings` parameter to `CliRunner.invoke` (#3896) |
| pallets/click | 3 | #3878 | 75 | review | −10 | −15 | −0 | no-untyped-def×4, no-redef×1 | 118 | Print `\x04` and `\x1a` input bytes as `^D` and `^Z` in `CliRunner` (#3878) |
| pallets/click | 4 | #3920 | 75 | review | −20 | −0 | −5 | no-redef×2, I001×1 | 509 | Drop support for Python 3.10 (#3920) |
| pallets/click | 5 | #3866 | 65 | review | −20 | −15 | −0 | no-untyped-def×59, no-redef×2 | 884 | Deprecate parameter names that are: not a Python identifier, or a Python Keyword |
| pallets/click | 6 | #3877 | 65 | review | −20 | −15 | −0 | no-untyped-def×7, no-redef×2 | 292 | Add `Parameter.spec` and deprecate `human_readable_name` (#3877) |
| pallets/click | 7 | #3876 | 55 | review | −30 | −15 | −0 | no-untyped-def×12, test-removed×1, no-redef×1 | 396 | Merge stable into main (#3876) |
| pallets/click | 8 | #3910 | 55 | review | −30 | −15 | −0 | no-untyped-def×7, no-redef×3 | 1178 | Merge stable into main (#3910) |
| pallets/click | 9 | #3902 | 45 | review | −40 | −15 | −0 | no-untyped-def×6, test-removed×2 | 315 | Help pages no longer break a line within a hyphenated word (#3902) |
| pallets/click | 10 | #3929 | 35 | review | −50 | −10 | −5 | test-removed×6, no-untyped-def×2, I001×1 | 396 | Remove deprecations 9.0 (#3929) |
| pallets/click | 11 | #3924 | 20 | review | −65 | −15 | −0 | no-untyped-def×53, S101×4, test-removed×4 | 2141 | Parser rewrite 2 (#3924) |
| pallets/click | 12 | #3851 | 0 | review | −100 | −15 | −5 | no-untyped-def×56, no-untyped-call×12, no-redef×3 | 1597 | Stable (#3851) |
| pallets/flask | 1 | 2a8a38b051fc | 100 | pass | −0 | −0 | −0 | — | 2 | support query in methodview |
| pallets/flask | 2 | #6176 | 100 | pass | −0 | −0 | −0 | — | 78 | add `versionchanged` for ctx signature change (#6176) |
| pallets/flask | 3 | 514fc6b3e840 | 100 | pass | −0 | −0 | −0 | — | 16 | Merge branch 'stable' |
| pallets/flask | 4 | 8b4fd5d18611 | 100 | pass | −0 | −0 | −0 | — | 16 | use header properties |
| pallets/flask | 5 | d086db856be1 | 100 | pass | −0 | −0 | −0 | — | 3 | fix typing |
| pallets/flask | 6 | d318b6834711 | 100 | pass | −0 | −0 | −0 | — | 4 | explain seek |
| pallets/flask | 7 | d73fa1cdcbd8 | 100 | pass | −0 | −0 | −0 | — | 4 | fix docs ref |
| pallets/flask | 8 | #6133 | 100 | pass | −0 | −0 | −0 | — | 16 | add `app.query` route decorator (#6133) |
| pallets/flask | 9 | 329c32b91693 | 90 | pass | −10 | −0 | −0 | assignment×1 | 69 | fix dev |
| pallets/flask | 10 | f2ef7a553e80 | 90 | review | −10 | −0 | −0 | assertions-reduced×1 | 25 | werkzeug 3.2 compat |
| pallets/flask | 11 | #6096 | 85 | pass | −0 | −15 | −0 | no-untyped-def×2 | 28 | Fix `.partition(":")` usage on potential IPv6 addresses (#6096) |
| pallets/flask | 12 | #6168 | 80 | review | −15 | −0 | −5 | F821×1, assertions-reduced×1, I001×1 | 500 | drop support for Python 3.10 (#6168) |
| psf/requests | 1 | #7498 | 100 | pass | −0 | −0 | −0 | — | 1 | Add type annotation for `Request.hooks` (#7498) |
| psf/requests | 2 | #7437 | 100 | pass | −0 | −0 | −0 | — | 4 | Constrain Response.reason to str (#7437) |
| psf/requests | 3 | #7436 | 100 | pass | −0 | −0 | −0 | — | 10 | Update JsonType containers to read-based collections (#7436) |
| psf/requests | 4 | 6e83187b8feb | 100 | pass | −0 | −0 | −0 | — | 12 | v2.34.2 |
| psf/requests | 5 | #7441 | 100 | pass | −0 | −0 | −0 | — | 5 | Move Request.headers back to Mapping (#7441) |
| psf/requests | 6 | b7b549b54571 | 100 | pass | −0 | −0 | −0 | — | 18 | v2.34.1 |
| psf/requests | 7 | #7460 | 100 | pass | −0 | −0 | −0 | — | 2 | docs: indent continuation line in Session.get :param params: (#7460) |
| psf/requests | 8 | #7431 | 100 | pass | −0 | −0 | −0 | — | 12 | Fix mutability issues with headers input types (#7431) |
| psf/requests | 9 | #7502 | 85 | pass | −5 | −10 | −0 | no-untyped-def×1, S113×1 | 15 | Fix `_encode_files` detection for `__getattr__`-based file wrappers (#7502) |
| psf/requests | 10 | #7505 | 80 | pass | −5 | −15 | −0 | no-untyped-def×3, S113×1, no-untyped-call×1 | 31 | Add hasattr checks for remaining protocol isinstance checks (#7505) |
| psf/requests | 11 | #7496 | 70 | review | −30 | −0 | −0 | assignment×1, no-redef×1, attr-defined×1 | 33 | Improve static typing of 3rd party imports  (#7496) |
| psf/requests | 12 | #7497 | 59 | review | −41 | −0 | −0 | attr-defined×4, arg-type×1 | 65 | Disable commonly ignored Pyright linting rules (#7497) |
