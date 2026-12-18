"""The metering proxy: forwards model calls unchanged and counts their tokens."""

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from forge import meter


class _Upstream(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        if self.path.endswith("/v1/messages") and request.get("stream"):
            events = [
                {"type": "message_start", "message": {"model": "claude-test", "usage": {
                    "input_tokens": 100, "output_tokens": 1,
                    "cache_read_input_tokens": 40, "cache_creation_input_tokens": 10}}},
                {"type": "content_block_delta", "delta": {"text": "hi"}},
                {"type": "message_delta", "usage": {"output_tokens": 25}},
            ]  # fmt: skip
            body = "".join(f"event: x\ndata: {json.dumps(e)}\n\n" for e in events).encode()
            content_type = "text/event-stream"
        elif self.path.endswith("/v1/messages"):
            body = json.dumps({"model": "claude-test", "usage": {
                "input_tokens": 12, "output_tokens": 7}}).encode()  # fmt: skip
            content_type = "application/json"
        else:  # OpenAI chat completions
            body = json.dumps({"model": "gpt-test", "usage": {
                "prompt_tokens": 50, "completion_tokens": 5,
                "prompt_tokens_details": {"cached_tokens": 20}}}).encode()  # fmt: skip
            content_type = "application/json"
        self.send_response(200)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def _upstream() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


def _post(url: str, payload: dict[str, object]) -> bytes:
    headers = {"content-type": "application/json"}
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)  # noqa: S310
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
        return bytes(response.read())


def test_counts_json_streams_and_openai() -> None:
    m = meter.Meter()
    with _upstream() as up, meter.proxy(m, {"anthropic": up, "openai": up}) as env:
        _post(f"{env['ANTHROPIC_BASE_URL']}/v1/messages", {"model": "claude-test"})
        streamed = _post(f"{env['ANTHROPIC_BASE_URL']}/v1/messages", {"stream": True})
        _post(f"{env['OPENAI_BASE_URL']}/chat/completions", {"model": "gpt-test"})
    assert b"message_delta" in streamed  # the stream is relayed unchanged
    claude = m.models["claude-test"]
    assert (claude.input, claude.output, claude.cache_read, claude.cache_write) == (112, 32, 40, 10)
    assert claude.requests == 2
    gpt = m.models["gpt-test"]
    assert (gpt.input, gpt.output, gpt.cache_read) == (30, 5, 20)
    assert m.requests == 3


def test_caps_refuse_further_calls() -> None:
    m = meter.Meter(request_cap=1)
    with _upstream() as up, meter.proxy(m, {"anthropic": up}) as env:
        _post(f"{env['ANTHROPIC_BASE_URL']}/v1/messages", {})
        with pytest.raises(urllib.error.HTTPError) as err:
            _post(f"{env['ANTHROPIC_BASE_URL']}/v1/messages", {})
    assert err.value.code == 429
    assert (m.requests, m.refused) == (1, 1)


def test_cost_uses_the_pinned_table_and_flags_unknown_models(tmp_path: Path) -> None:
    table = tmp_path / "prices.yaml"
    table.write_text(
        "as_of: '2026-12-18'\nruntime: 0\nmodels:\n  claude-:\n    input: 3\n    output: 15\n"
        "    cache_read: 0.3\n    cache_write: 3.75\n"
    )
    pricing = meter.load_pricing(table)
    m = meter.Meter()
    m.record("claude-x", {"input": 1_000_000, "output": 100_000, "cache_read": 0, "cache_write": 0})
    assert meter.effort(m, 30, 1, pricing).cost_usd == 4.5
    m.record("other", {"input": 10, "output": 0, "cache_read": 0, "cache_write": 0})
    priced = meter.effort(m, 30, 1, pricing)
    assert priced.cost_note == "partial: no price for other"
    assert meter.effort(m, 30, 1, None).cost_usd is None  # no table, no guessed cost
