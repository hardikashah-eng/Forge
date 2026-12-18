# Forge baseline on merged PRs

Each PR was scored **3 times**. A PR is reproducible when every run gives the same fingerprint; the ranking is stable when it is identical across runs.

| Project | PRs | Reproducible | Pass | Review | Block | Median score | ρ(score, lines) |
|---|---|---|---|---|---|---|---|
| Textualize/rich | 15 | 15/15 | 13 | 2 | 0 | 85 | -0.57 |
| encode/httpx | 15 | 15/15 | 15 | 0 | 0 | 100 | -0.26 |
| pallets/click | 15 | 15/15 | 4 | 11 | 0 | 0 | -0.69 |
| pallets/flask | 15 | 15/15 | 13 | 2 | 0 | 100 | -0.68 |
| psf/requests | 15 | 15/15 | 15 | 0 | 0 | — | — |

## Every PR, ranked within its project

| Project | Rank | PR | Score | Gate | Defects | Hygiene | Cosmetic | Top finding codes | Lines | Title |
|---|---|---|---|---|---|---|---|---|---|---|
| Textualize/rich | 1 | a9c4aaba7ead | 100 | pass | −0 | −0 | −0 | — | 9 | support html inline |
| Textualize/rich | 2 | #3941 | 95 | pass | −0 | −0 | −5 | UP007×3, I001×1, E501×1 | 13 | Merge pull request #3941 from SudheerKovvuru/fix-save-html-typing |
| Textualize/rich | 3 | #4079 | 95 | pass | −0 | −0 | −5 | E501×1 | 24 | Merge pull request #4079 from Textualize/inline-table-code |
| Textualize/rich | 4 | #4251 | 90 | pass | −5 | −0 | −5 | E501×8, UP006×1, B905×1 | 2672 | Merge pull request #4251 from Textualize/py315 |
| Textualize/rich | 5 | #4076 | 85 | pass | −10 | −0 | −5 | E501×1, no-untyped-def×1 | 36 | Merge pull request #4076 from Textualize/ansi-newline |
| Textualize/rich | 6 | #4252 | 85 | pass | −5 | −5 | −5 | UP006×9, UP045×3, UP007×2 | 243 | Merge pull request #4252 from Textualize/reformatpy315 |
| Textualize/rich | 7 | #4077 | 80 | pass | −20 | −0 | −0 | no-untyped-def×1, arg-type×1 | 21 | Merge pull request #4077 from Textualize/isattry |
| Textualize/rich | 8 | #4075 | 70 | review | −25 | −0 | −5 | UP007×1, attr-defined×1, F811×1 | 37 | Merge pull request #4075 from Textualize/empty-end |
| Textualize/rich | 9 | #4253 | 10 | review | −85 | −0 | −5 | E501×114, UP035×40, UP037×25 | 2504 | Merge pull request #4253 from Textualize/typing-updates |
| Textualize/rich | 10 | #4080 | n/a | pass | −0 | −0 | −0 | — | 8 | Merge pull request #4080 from Textualize/bump1500 |
| Textualize/rich | 11 | 46cebbb032f9 | n/a | pass | −0 | −0 | −0 | — | 3 | fix changelog |
| Textualize/rich | 12 | 6ac483cbea39 | n/a | pass | −0 | −0 | −0 | — | 4 | correction |
| Textualize/rich | 13 | 7d1483398fac | n/a | pass | −0 | −0 | −0 | — | 14 | Revise AI policy for PRs and issue submissions |
| Textualize/rich | 14 | #4175 | n/a | pass | −0 | −0 | −0 | — | 1546 | Merge pull request #4175 from Textualize/fix-readme-master-to-main |
| Textualize/rich | 15 | #4073 | n/a | pass | −0 | −0 | −0 | — | 9 | Merge pull request #4073 from Textualize/bump1434 |
| encode/httpx | 1 | #3773 | 100 | pass | −0 | −0 | −0 | — | 5 | Adapt test_response_decode_text_using_autodetect for chardet 6.0 (#3773) |
| encode/httpx | 2 | #3832 | 100 | pass | −0 | −0 | −0 | — | 18 | Version 1.0 (#3832) |
| encode/httpx | 3 | #3871 | 100 | pass | −0 | −0 | −0 | — | 4 | Release 0.29 (#3871) |
| encode/httpx | 4 | #3699 | 95 | pass | −5 | −0 | −0 | F405×1 | 7 | Expose `FunctionAuth` in `__all__` (#3699) |
| encode/httpx | 5 | #3834 | n/a | pass | −0 | −0 | −0 | — | 2 | Update PR template (#3834) |
| encode/httpx | 6 | #3589 | n/a | pass | −0 | −0 | −0 | — | 4 | [docs] Remove load_ssl_context & load_verify_locations DEBUG log (#3589) |
| encode/httpx | 7 | #3677 | n/a | pass | −0 | −0 | −0 | — | 4 | Bump actions/setup-python from 5 to 6 (#3677) |
| encode/httpx | 8 | #3665 | n/a | pass | −0 | −0 | −0 | — | 2 | Update dependencies (#3665) |
| encode/httpx | 9 | #3579 | n/a | pass | −0 | −0 | −0 | — | 40 | Documentation for SSL_CERT_FILE and SSL_CERT_DIR (#3579) |
| encode/httpx | 10 | #3836 | n/a | pass | −0 | −0 | −0 | — | 4 | Add Python 3.14 to the test matrix (#3836) |
| encode/httpx | 11 | #3649 | n/a | pass | −0 | −0 | −0 | — | 4 | Update compatibility.md with documentation of exceptions differences (#3649) |
| encode/httpx | 12 | #3703 | n/a | pass | −0 | −0 | −0 | — | 2 | docs/ssl: fix typo (#3703) |
| encode/httpx | 13 | #3692 | n/a | pass | −0 | −0 | −0 | — | 2 | Fixed a syntax error in the file upload example (#3692) |
| encode/httpx | 14 | #3872 | n/a | pass | −0 | −0 | −0 | — | 2 | Fix Python version in publish.yml (#3872) |
| encode/httpx | 15 | #3831 | n/a | pass | −0 | −0 | −0 | — | 39 | Revise contributing guidelines for HTTPX (#3831) |
| pallets/click | 1 | #3921 | 90 | pass | −10 | −0 | −0 | no-untyped-def×1 | 42 | Python 3.11 cleanups (#3921) |
| pallets/click | 2 | #3920 | 75 | review | −20 | −0 | −5 | no-redef×2, I001×1 | 509 | Drop support for Python 3.10 (#3920) |
| pallets/click | 3 | #3878 | 50 | review | −50 | −0 | −0 | no-untyped-def×4, no-redef×1 | 118 | Print `\x04` and `\x1a` input bytes as `^D` and `^Z` in `CliRunner` (#3878) |
| pallets/click | 4 | #3896 | 20 | review | −80 | −0 | −0 | no-untyped-def×8 | 218 | Add `context_settings` parameter to `CliRunner.invoke` (#3896) |
| pallets/click | 5 | #3877 | 10 | review | −90 | −0 | −0 | no-untyped-def×7, no-redef×2 | 292 | Add `Parameter.spec` and deprecate `human_readable_name` (#3877) |
| pallets/click | 6 | #3866 | 0 | review | −610 | −0 | −0 | no-untyped-def×59, no-redef×2 | 884 | Deprecate parameter names that are: not a Python identifier, or a Python Keyword |
| pallets/click | 7 | #3876 | 0 | review | −150 | −0 | −0 | no-untyped-def×12, no-redef×1, test-removed×1 | 396 | Merge stable into main (#3876) |
| pallets/click | 8 | #3924 | 0 | review | −645 | −15 | −0 | no-untyped-def×53, S101×4, test-removed×4 | 2141 | Parser rewrite 2 (#3924) |
| pallets/click | 9 | #3929 | 0 | review | −140 | −0 | −5 | test-removed×6, no-untyped-def×2, I001×1 | 396 | Remove deprecations 9.0 (#3929) |
| pallets/click | 10 | #3851 | 0 | review | −790 | −5 | −5 | no-untyped-def×56, no-untyped-call×12, no-redef×3 | 1597 | Stable (#3851) |
| pallets/click | 11 | #3902 | 0 | review | −100 | −0 | −0 | no-untyped-def×6, test-removed×2 | 315 | Help pages no longer break a line within a hyphenated word (#3902) |
| pallets/click | 12 | #3910 | 0 | review | −100 | −0 | −0 | no-untyped-def×7, no-redef×3 | 1178 | Merge stable into main (#3910) |
| pallets/click | 13 | #3801 | n/a | pass | −0 | −0 | −0 | — | 8 | Start 8.5.1. (#3801) |
| pallets/click | 14 | #3911 | n/a | pass | −0 | −0 | −0 | — | 73 | Merge stable into main (#3911) |
| pallets/click | 15 | #3918 | n/a | pass | −0 | −0 | −0 | — | 3 | The parameter receives an open file object, not a path (#3918) |
| pallets/flask | 1 | 2a8a38b051fc | 100 | pass | −0 | −0 | −0 | — | 2 | support query in methodview |
| pallets/flask | 2 | #6176 | 100 | pass | −0 | −0 | −0 | — | 78 | add `versionchanged` for ctx signature change (#6176) |
| pallets/flask | 3 | 514fc6b3e840 | 100 | pass | −0 | −0 | −0 | — | 16 | Merge branch 'stable' |
| pallets/flask | 4 | 8b4fd5d18611 | 100 | pass | −0 | −0 | −0 | — | 16 | use header properties |
| pallets/flask | 5 | d086db856be1 | 100 | pass | −0 | −0 | −0 | — | 3 | fix typing |
| pallets/flask | 6 | d318b6834711 | 100 | pass | −0 | −0 | −0 | — | 4 | explain seek |
| pallets/flask | 7 | d73fa1cdcbd8 | 100 | pass | −0 | −0 | −0 | — | 4 | fix docs ref |
| pallets/flask | 8 | #6133 | 100 | pass | −0 | −0 | −0 | — | 16 | add `app.query` route decorator (#6133) |
| pallets/flask | 9 | 329c32b91693 | 90 | pass | −10 | −0 | −0 | assignment×1 | 69 | fix dev |
| pallets/flask | 10 | #6096 | 80 | pass | −20 | −0 | −0 | no-untyped-def×2 | 28 | Fix `.partition(":")` usage on potential IPv6 addresses (#6096) |
| pallets/flask | 11 | f2ef7a553e80 | 80 | review | −20 | −0 | −0 | assertions-reduced×1 | 25 | werkzeug 3.2 compat |
| pallets/flask | 12 | #6168 | 70 | review | −25 | −0 | −5 | F821×1, I001×1, assertions-reduced×1 | 500 | drop support for Python 3.10 (#6168) |
| pallets/flask | 13 | 3596b1ab61ce | n/a | pass | −0 | −0 | −0 | — | 1 | add entry |
| pallets/flask | 14 | 41cb747cd5a9 | n/a | pass | −0 | −0 | −0 | — | 6 | fix link |
| pallets/flask | 15 | d04a0c15a83c | n/a | pass | −0 | −0 | −0 | — | 4 | fix example typo |
| psf/requests | 1 | #7598 | n/a | pass | −0 | −0 | −0 | — | 2 | Bump https://github.com/astral-sh/ruff-pre-commit (#7598) |
| psf/requests | 2 | #7636 | n/a | pass | −0 | −0 | −0 | — | 8 | Bump the actions group with 4 updates (#7636) |
| psf/requests | 3 | #7596 | n/a | pass | −0 | −0 | −0 | — | 14 | Bump the actions group with 2 updates (#7596) |
| psf/requests | 4 | #7609 | n/a | pass | −0 | −0 | −0 | — | 2 | Update lock-issues.yml to latest dependencies (#7609) |
| psf/requests | 5 | #7628 | n/a | pass | −0 | −0 | −0 | — | 6 | Bump the actions group with 3 updates (#7628) |
| psf/requests | 6 | #7591 | n/a | pass | −0 | −0 | −0 | — | 6 | Bump the actions group with 3 updates (#7591) |
| psf/requests | 7 | #7608 | n/a | pass | −0 | −0 | −0 | — | 2 | Bump https://github.com/astral-sh/ruff-pre-commit (#7608) |
| psf/requests | 8 | #7640 | n/a | pass | −0 | −0 | −0 | — | 14 | Bump the actions group with 2 updates (#7640) |
| psf/requests | 9 | #7603 | n/a | pass | −0 | −0 | −0 | — | 2 | Bump https://github.com/astral-sh/ruff-pre-commit (#7603) |
| psf/requests | 10 | #7606 | n/a | pass | −0 | −0 | −0 | — | 2 | Bump https://github.com/astral-sh/ruff-pre-commit (#7606) |
| psf/requests | 11 | #7590 | n/a | pass | −0 | −0 | −0 | — | 2 | Bump https://github.com/astral-sh/ruff-pre-commit (#7590) |
| psf/requests | 12 | #7576 | n/a | pass | −0 | −0 | −0 | — | 2 | Fix link to AI Policy in CONTRIBUTING.md (#7576) |
| psf/requests | 13 | #7616 | n/a | pass | −0 | −0 | −0 | — | 2 | Bump https://github.com/astral-sh/ruff-pre-commit (#7616) |
| psf/requests | 14 | #7597 | n/a | pass | −0 | −0 | −0 | — | 2 | Bump https://github.com/astral-sh/ruff-pre-commit (#7597) |
| psf/requests | 15 | #7562 | n/a | pass | −0 | −0 | −0 | — | 2 | Bump https://github.com/astral-sh/ruff-pre-commit (#7562) |
