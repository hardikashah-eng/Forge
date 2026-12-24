# shadow-report reads Forge's verdict, not one quoted in a reply

Status: **built** (bug fix). December 22, 2026.

Nothing here changes a locked spec, a score, a gate, a status or the scorecard's fingerprint. Only which recorded verdict `forge shadow-report` grades for a merged PR.

## Problem

`forge post` records each verdict in the scorecard comment as a line of its own:

```text
<!-- forge-scorecard -->
<!-- forge-verdict gate=block sha=<commit> -->
> [Disagree with this verdict?](…)
```

`shadow.recorded_verdict` walks a PR's comments oldest first and keeps the last one where the tag appears **anywhere** in the body. Forge keeps one scorecard comment per PR and edits it in place, so its comment is usually the oldest one; any later comment carrying the tag wins. That includes:

- a reply that quotes an older scorecard (`> <!-- forge-verdict gate=block … -->`) to argue with it;
- a reply that pastes the scorecard's source in a fenced or indented code block;
- a sentence that mentions the tag inline.

The report then grades the quoted, stale verdict (say BLOCK at the first push) instead of the one Forge last recorded (PASS at the merged head). Reproduced on `main`: with Forge's PASS comment followed by a reply quoting an older BLOCK scorecard, `recorded_verdict` returned `("block", <old sha>)`.

## Fix

A tag counts only where Forge writes it: at the very start of a line, outside fenced code blocks (```` ``` ```` or `~~~`). Quoted lines start with `>`, indented code with four spaces and inline mentions with other words, so none of them match. Among the comments that still carry a tag, the newest wins, as before.

`recorded_verdict` keeps its signature; the line scan is a new private helper, `_own_tag`.

## What can change

- `forge shadow-report` output: on merged PRs where someone quoted or pasted an older scorecard, the graded verdict is now Forge's own last verdict, so catch rate, review load, precision and lift can move. PRs whose only tag sits in a quote or code block drop out of the graded set.
- Scores, gates, statuses, fingerprints, posted comments: unchanged.

## Trade-offs and assumptions

- Assumes Forge always writes the tag at the start of a line. True of every version on `main` (`post_note` returns it first, ending in a newline, and `cli._post` puts notes on their own lines).
- A comment that someone pasted whole as a top-level comment, unquoted and outside a code block, still looks like Forge's. Telling it apart needs the comment's author compared with the token's own user, which costs an API call per PR and fails for some token kinds; left as a follow-up, same as PR #98's publisher lookup.
- Fences are matched by their first three characters; a closing fence longer than its opener is treated as closing it. CommonMark has finer rules, but a scorecard pasted in a code block closes it the ordinary way.

## Tests

`tests/test_shadow_verdict_quotes.py`: a quoting reply, fenced (```` ``` ````, `~~~`, ```` ```markdown ````) and indented pastes, and an inline mention are not verdicts (these fail on `main`); a tag after a closed fence, after an agent-gate note, with CRLF line ends, and "newest of Forge's own wins" still hold.
