"""The metering proxy when the provider can't be reached: a clear 502, and the cap untouched."""

import json
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from forge import meter


class _Answers(BaseHTTPRequestHandler):
    """A provider that answers every call with a small usage record."""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("content-length") or 0))
        body = json.dumps({"model": "gpt-test", "usage": {"prompt_tokens": 3}}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Hangs(BaseHTTPRequestHandler):
    """A provider that takes the call and closes the connection without an answer."""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("content-length") or 0))
        self.close_connection = True


class _Refuses(BaseHTTPRequestHandler):
    """A provider that answers with its own error, which the proxy relays as it is."""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("content-length") or 0))
        body = b'{"error": {"message": "overloaded"}}'
        self.send_response(529)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def _serve(handler: type[BaseHTTPRequestHandler]) -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _closed_port() -> str:
    """An address where nothing listens, so connecting is refused."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}"


def _post(url: str) -> tuple[int, bytes]:
    request = urllib.request.Request(  # noqa: S310 - local test servers
        url, data=b"{}", headers={"content-type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            return response.status, bytes(response.read())
    except urllib.error.HTTPError as err:
        return err.code, bytes(err.read())


def _error(body: bytes) -> dict[str, str]:
    parsed = json.loads(body)
    assert parsed["type"] == "error"
    return dict(parsed["error"])


def test_refused_connection_answers_502_and_is_not_counted() -> None:
    m = meter.Meter()
    with meter.proxy(m, {"anthropic": _closed_port()}) as env:
        status, body = _post(f"{env['ANTHROPIC_BASE_URL']}/v1/messages")
    assert status == 502
    error = _error(body)
    assert error["type"] == "api_error"
    assert "unreachable" in error["message"]
    assert "Connection refused" in error["message"]
    assert (m.requests, m.refused, m.models) == (0, 0, {})


def test_dropped_connection_answers_502_and_is_not_counted() -> None:
    m = meter.Meter()
    with _serve(_Hangs) as up, meter.proxy(m, {"openai": up}) as env:
        status, body = _post(f"{env['OPENAI_BASE_URL']}/chat/completions")
    assert status == 502
    assert "unreachable" in _error(body)["message"]
    assert m.requests == 0


def test_unreachable_calls_leave_the_request_cap_for_real_ones() -> None:
    m = meter.Meter(request_cap=1)
    with (
        _serve(_Answers) as up,
        meter.proxy(m, {"anthropic": _closed_port(), "openai": up}) as env,
    ):
        assert _post(f"{env['ANTHROPIC_BASE_URL']}/v1/messages")[0] == 502
        assert _post(f"{env['ANTHROPIC_BASE_URL']}/v1/messages")[0] == 502
        assert _post(f"{env['OPENAI_BASE_URL']}/chat/completions")[0] == 200
        status, body = _post(f"{env['OPENAI_BASE_URL']}/chat/completions")
    assert status == 429  # the cap still holds once a call really went through
    assert _error(body)["type"] == "rate_limit_error"
    assert (m.requests, m.refused) == (1, 1)
    assert m.models["gpt-test"].input == 3


def test_provider_errors_are_still_relayed_and_counted() -> None:
    m = meter.Meter()
    with _serve(_Refuses) as up, meter.proxy(m, {"anthropic": up}) as env:
        status, body = _post(f"{env['ANTHROPIC_BASE_URL']}/v1/messages")
    assert (status, body) == (529, b'{"error": {"message": "overloaded"}}')
    assert m.requests == 1  # the provider saw it, so it counts


def test_release_uncounts_one_admitted_request() -> None:
    m = meter.Meter(request_cap=1)
    assert m.admit() is None
    assert m.admit() is not None
    m.release()
    assert m.requests == 0
    assert m.admit() is None  # the released slot is free again
    m.release()
    m.release()  # never below zero
    assert m.requests == 0
    assert m.refused == 1  # a refusal stays on the record
