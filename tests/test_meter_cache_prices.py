"""Cache tokens with no cache price make the cost partial; they're never priced at zero."""

from pathlib import Path

from forge import meter

M = 1_000_000


def _pricing(tmp_path: Path, model_lines: str) -> meter.Pricing:
    table = tmp_path / "prices.yaml"
    table.write_text("as_of: '2026-12-18'\nmodels:\n  claude-:\n" + model_lines)
    return meter.load_pricing(table)


def _used(cache_read: int, cache_write: int) -> meter.Meter:
    m = meter.Meter()
    counts = {"input": M, "output": M // 10, "cache_read": cache_read, "cache_write": cache_write}
    m.record("claude-x", counts)
    return m


def test_cache_reads_without_a_price_make_the_cost_partial(tmp_path: Path) -> None:
    pricing = _pricing(tmp_path, "    input: 3\n    output: 15\n    cache_write: 3.75\n")
    e = meter.effort(_used(2 * M, 0), 0, 0, pricing)
    assert e.cost_note == "partial: no price for claude-x cache reads"
    assert e.cost_usd == 4.5  # input and output only; the cache reads aren't guessed


def test_cache_writes_without_a_price_make_the_cost_partial(tmp_path: Path) -> None:
    pricing = _pricing(tmp_path, "    input: 3\n    output: 15\n    cache_read: 0.3\n")
    e = meter.effort(_used(M, M), 0, 0, pricing)
    assert e.cost_note == "partial: no price for claude-x cache writes"
    assert e.cost_usd == 4.8


def test_both_cache_prices_missing_are_both_named(tmp_path: Path) -> None:
    pricing = _pricing(tmp_path, "    input: 3\n    output: 15\n")
    m = _used(M, M)
    m.record("other", {"input": 10, "output": 0, "cache_read": 0, "cache_write": 0})
    e = meter.effort(m, 0, 0, pricing)
    assert e.cost_note == (
        "partial: no price for claude-x cache reads, claude-x cache writes, other"
    )


def test_missing_cache_prices_dont_matter_without_cache_tokens(tmp_path: Path) -> None:
    pricing = _pricing(tmp_path, "    input: 3\n    output: 15\n")
    e = meter.effort(_used(0, 0), 0, 0, pricing)
    assert (e.cost_usd, e.cost_note) == (4.5, "priced")


def test_a_zero_cache_price_is_a_price(tmp_path: Path) -> None:
    pricing = _pricing(tmp_path, "    input: 3\n    output: 15\n    cache_read: 0\n"
                       "    cache_write: 0\n")  # fmt: skip
    e = meter.effort(_used(M, M), 0, 0, pricing)
    assert (e.cost_usd, e.cost_note) == (4.5, "priced")


def test_listed_cache_prices_are_charged(tmp_path: Path) -> None:
    pricing = _pricing(tmp_path, "    input: 3\n    output: 15\n    cache_read: 0.3\n"
                       "    cache_write: 3.75\n")  # fmt: skip
    e = meter.effort(_used(2 * M, 400_000), 0, 0, pricing)
    assert (e.cost_usd, e.cost_note) == (6.6, "priced")
