# Pricing tables: accept an unquoted `as_of` date

## Problem

`meter.load_pricing` reads a pricing table with `yaml.safe_load` and validates it as
`Pricing`, whose `as_of` is a `str`. YAML reads an unquoted `as_of: 2026-12-18` as a
`datetime.date`, so the table fails validation and `forge agent qualify --pricing` (and the
MCP `qualify` tool's `pricing_path`) stop with a pydantic `ValidationError` traceback before
any case runs. `pricing/README.md` names tables by date and quotes the date in its example,
but nothing says the quotes are required, and a bare date is the natural way to write one.

## Change

A `mode="before"` validator on `Pricing.as_of` turns a `date` (or `datetime`, a subclass)
into its ISO string. Strings pass through unchanged; anything else (a number, a list) is still
rejected, as before. `Pricing.as_of` stays a `str`, so `Effort.pricing_as_of` and every report
that records it keep the same type and the same text a quoted table would give.

## What can move

Only runs that used to crash now load: a table with a bare date gives `pricing_as_of` equal
to the quoted form (`"2026-12-18"`). A bare timestamp gives `"2026-12-18T09:30:00"`. No score,
dimension, gate or Compliance tier reads `as_of`; quoted tables behave exactly as before.

## Trade-offs

- Normalising in the model rather than in `load_pricing` also covers anyone who builds
  `Pricing` from parsed YAML themselves; the cost is a validator on a shared model.
- A timestamp keeps its time part rather than being cut to a date, so nothing written in the
  table is dropped.
