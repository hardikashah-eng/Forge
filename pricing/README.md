# Pricing tables

Forge ships **no model prices**: they change, and a guessed price would make every cost comparison wrong. To get costs in qualification reports and effort records, write a table from your provider's current price page and pass it with `--pricing`:

```yaml
# pricing/2026-12-18.yaml: checked against the provider's price page on this date
as_of: "2026-12-18"
currency: USD
runner_per_minute: 0.008        # your sandbox's compute cost per minute (optional)
models:                          # USD per million tokens; a key may be a prefix of model ids
  example-model-large:
    input: 0.0
    output: 0.0
    cache_read: 0.0
    cache_write: 0.0
```

Name each table by the date it was checked and never edit one after it has been used: the report records `pricing_as_of`, so costs from different runs stay comparable. Models missing from the table are reported as `partial: no price for …`, never priced at zero. The same goes for a model's cache prices: if a run used cache reads or writes and the table leaves `cache_read` or `cache_write` out, the cost is `partial: no price for <model> cache reads` (or `cache writes`). Write `0.0` for a model whose cache really is free.
