# Encode branch and label values in GitHub history queries

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. Scores, gate rules and every scoring dimension are unchanged.

## Problem

Two read-only history fetchers pasted a caller's value straight into a GitHub query string:

- `ci_history.fetch_github` built `actions/runs?branch={branch}&event=push&...`. The branch comes from `forge ci-history --branch`.
- `github_history.issues_with_label` built `issues?state=all&labels={label}`. Today its only caller (`forge shadow`) passes the constant `forge-feedback`, so this one was latent.

Git allows branch names with `&`, `#` and `+`, and GitHub labels may hold spaces. With the raw value:

- `fix-a&b` became `branch=fix-a` plus a stray `b` parameter, so Forge read CI for the wrong branch (or none) and the L4 "broke main" outcomes it saves were wrong or empty, with no error.
- `feat#12` turned everything after `#` into a URL fragment: the query lost `event=push`, `per_page` and `page`, so the history mixed in non-push runs and paging stopped after one page.
- `c++` reached GitHub as `c  ` (a `+` decodes as a space).
- A space (`needs review`) made `http.client` reject the request with `InvalidURL`.

## Change

Both functions now build their query with `urllib.parse.urlencode`, so each value reaches GitHub as exactly one parameter. In `ci_history` the `page` parameter stays last, as the existing paging test expects. Values that were already safe (`main`, `release/1.0`, `forge-feedback`) produce the same request GitHub already answered: `/` is sent as `%2F`, which GitHub decodes to `/`.

Tests: `tests/test_query_encoding.py` parses each request URL and checks that the branch or label comes back as one value, that no fragment or space is present, and that no extra parameters appear. Nine of its cases fail on `main` (including `a%26b`, which `main` sends as a literal `&`); the `release/1.0` and `x=y` cases pass on both and guard against regressions for ordinary names.

## What could move

- `forge ci-history` output (`ci.jsonl`) for a branch whose name holds `&`, `#`, `+` or a space: it now holds that branch's push runs instead of another branch's, a mixed set, or a crash. Through `forge outcomes --ci-history`, the L4 "broke main" labels, and anything calibrated or replayed from them, can change for such repositories.
- `forge shadow` feedback issues: unchanged while the label is the `forge-feedback` constant.
- No gate, score or PR comment changes for ordinary branch names.

## Trade-offs and limits

- GitHub's `labels` parameter is a comma-separated list. A single label containing a comma still can't be asked for; encoding the comma as `%2C` doesn't change how GitHub splits it. Not worth working around while the only label is a constant.
- `repository` is still pasted into the path unencoded. It comes from `owner/name`, whose characters GitHub restricts, so it was left alone.
