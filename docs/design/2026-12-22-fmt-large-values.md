# Numbers in explain tables never use scientific notation

Status: **built**. December 22, 2026.

## The bug

`report._fmt` renders every non-integer signal value in the explain table (`forge explain`, the MCP `explain` tool, and each dimension's fold-out in the scorecard comment) with `:.3g`. Python's `g` format switches to scientific notation once a value has more whole digits than significant figures, or is below 0.0001:

| Value | Before | After |
|---|---|---|
| Scope size ratio 1234.5 (a 3,703-line PR vs a typical 3) | `1.23e+03` | `1234` |
| 999.96 (rounds up to four digits) | `1e+03` | `1000` |
| 12345.67 | `1.23e+04` | `12346` |
| a normalized value of 0.0000123 | `1.23e-05` | `0.0000123` |
| 0.5, 12.345, 123.456, 2.0 | `0.5`, `12.3`, `123`, `2` | unchanged |

A reviewer reading "Measured: 1.23e+03" next to "Bad: 3" has to decode the exponent to see how far past the anchor the PR is; a custom dimension with large anchors (e.g. lines, bytes, milliseconds) shows the same thing in its Good and Bad columns.

## The fix

Keep `:.3g` whenever it gives a plain decimal, so every value that rendered without an exponent renders exactly as before. When it would use an exponent:

- **1000 or more:** show every whole digit and drop the fraction (`:.0f`). Dropping digits to keep three significant figures (`1230`) would read as an exact count.
- **below 0.0001:** show the same three significant figures positionally (`0.0000123`).

No imports are added, so the change touches only the `_fmt` body.

## What can move

Only Markdown text: the Measured, Good, Bad, Weight and Normalized cells, and the Compliance Count and Points lost cells, for values that previously rendered with an exponent. Scores, gates, verdicts, fingerprints and the JSON scorecard are computed before formatting and do not change.

## Trade-offs and assumptions

- Values of 1000 or more lose their fraction (`1234.5` shows as `1234`; `:.0f` rounds half to even). Before, they lost far more (`1.23e+03`).
- Non-finite values (`inf`, `nan`) still render as before (`inf`, `nan`); `:.3g` gives no exponent for them.
