"""Measured effort: a local metering proxy for model APIs, and priced effort records.

During qualification the agent's model calls go through this proxy, which Forge runs, so
tokens are **measured**, not self-reported. The agent is pointed at it by its usual base-URL
variables (``ANTHROPIC_BASE_URL``, ``OPENAI_BASE_URL``). The proxy forwards each request
unchanged, streams the answer back, and reads the ``usage`` the provider returns, in JSON
or server-sent events, for the Anthropic Messages API and OpenAI's Chat Completions and
Responses APIs. Once a case's token or request cap is reached it answers 429, so the cap
holds even if the agent ignores it. If the provider can't be reached (DNS failure, connection
refused, connection dropped before an answer) it answers 502 with the reason, and the call
doesn't count against the request cap, because it never reached a model.

Cost is tokens × a **pinned, dated price table** that the user supplies (``--pricing``,
see ``pricing/README.md``). Forge ships no prices, because they change; without a table,
cost is reported as not priced rather than guessed.
"""

from __future__ import annotations

import http.client
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator

UPSTREAMS = {"anthropic": "https://api.anthropic.com", "openai": "https://api.openai.com"}
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
        "trailers", "transfer-encoding", "upgrade", "host", "content-length",
        "accept-encoding"}  # fmt: skip
_FIELDS = ("input", "output", "cache_read", "cache_write")


class Tokens(BaseModel):
    """Token counts for one model."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    requests: int = 0

    @property
    def total(self) -> int:
        return self.input + self.output + self.cache_read + self.cache_write


def usage_of(obj: Any) -> tuple[str | None, dict[str, int]] | None:
    """The model and token counts in one response object or stream event, if any."""
    if not isinstance(obj, dict):
        return None
    model = obj.get("model")
    usage = obj.get("usage")
    for nested in ("message", "response"):  # Anthropic message_start, OpenAI response.*
        inner = obj.get(nested)
        if usage is None and isinstance(inner, dict):
            usage = inner.get("usage")
            model = model or inner.get("model")
    if not isinstance(usage, dict):
        return None
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    cached = int(details.get("cached_tokens") or 0) if isinstance(details, dict) else 0
    counts = {
        "input": int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
        "output": int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
        "cache_read": int(usage.get("cache_read_input_tokens") or 0) + cached,
        "cache_write": int(usage.get("cache_creation_input_tokens") or 0),
    }
    if "prompt_tokens" in usage or "input_tokens_details" in usage:
        counts["input"] = max(0, counts["input"] - cached)  # OpenAI counts cached inside input
    return (str(model) if model else None), counts


class Meter:
    """Thread-safe token totals with caps."""

    def __init__(self, token_cap: int | None = None, request_cap: int | None = None) -> None:
        self.token_cap = token_cap
        self.request_cap = request_cap
        self.models: dict[str, Tokens] = {}
        self.requests = 0
        self.refused = 0
        self._lock = threading.Lock()

    def total(self) -> int:
        return sum(t.total for t in self.models.values())

    def admit(self) -> str | None:
        """Count a request, or say why the cap refuses it."""
        with self._lock:
            if self.request_cap is not None and self.requests >= self.request_cap:
                self.refused += 1
                return f"forge: request cap of {self.request_cap} reached"
            if self.token_cap is not None and self.total() >= self.token_cap:
                self.refused += 1
                return f"forge: token cap of {self.token_cap} reached"
            self.requests += 1
            return None

    def release(self) -> None:
        """Uncount a request that ``admit`` let through but that never reached a model."""
        with self._lock:
            self.requests = max(0, self.requests - 1)

    def record(self, model: str | None, counts: dict[str, int]) -> None:
        with self._lock:
            tokens = self.models.setdefault(model or "unknown", Tokens())
            for field in _FIELDS:
                setattr(tokens, field, getattr(tokens, field) + counts.get(field, 0))
            tokens.requests += 1


def _merge(found: list[tuple[str | None, dict[str, int]]]) -> tuple[str | None, dict[str, int]]:
    """One response's usage from its events: counts are cumulative, so take the largest."""
    model = next((m for m, _ in found if m), None)
    return model, {f: max(c.get(f, 0) for _, c in found) for f in _FIELDS}


class _Handler(BaseHTTPRequestHandler):
    server: _MeterServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _forward(self) -> None:
        prefix, _, rest = self.path.lstrip("/").partition("/")
        upstream = self.server.upstreams.get(prefix)
        if upstream is None:
            self.send_error(404, f"unknown route /{prefix}; use /anthropic or /openai")
            return
        target = f"{upstream.rstrip('/')}/{rest}"
        if not target.startswith(("https://", "http://")):
            self.send_error(502, "upstream must be http(s)")
            return
        refusal = self.server.meter.admit()
        if refusal:
            self._error(429, "rate_limit_error", refusal)
            return
        length = int(self.headers.get("content-length") or 0)
        data = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in _HOP}
        request = urllib.request.Request(  # noqa: S310 - scheme checked above
            target, data=data, headers=headers, method=self.command
        )
        response = self._open(request, upstream)
        if response is None:
            return
        with response:
            self.send_response(response.status)
            for key, value in response.headers.items():
                if key.lower() not in _HOP:
                    self.send_header(key, value)
            self.send_header("connection", "close")
            self.end_headers()
            self._relay(response)

    def _open(self, request: urllib.request.Request, upstream: str) -> Any:
        """The provider's answer, or None once a 502 has said it couldn't be reached."""
        try:
            return urllib.request.urlopen(request, timeout=600)  # noqa: S310 - scheme checked
        except urllib.error.HTTPError as err:
            return err  # the provider answered with an error: relay it as it is
        except (OSError, http.client.HTTPException) as err:
            # No answer at all (DNS, refused, reset, timeout): nothing reached a model.
            self.server.meter.release()
            reason = err.reason if isinstance(err, urllib.error.URLError) else err
            message = f"forge: upstream {upstream} unreachable: {reason or type(err).__name__}"
            self._error(502, "api_error", message)
            return None

    def _error(self, status: int, kind: str, message: str) -> None:
        """Answer with an error body both Anthropic and OpenAI clients can read."""
        body = json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _relay(self, response: Any) -> None:
        streaming = "text/event-stream" in (response.headers.get("content-type") or "")
        found: list[tuple[str | None, dict[str, int]]] = []
        buffer = b""
        read = getattr(response, "read1", None) or response.read
        while chunk := read(65536):
            self.wfile.write(chunk)
            self.wfile.flush()
            buffer += chunk
            if streaming:
                *lines, buffer = buffer.split(b"\n")
                found += [u for line in lines if (u := _event_usage(line))]
        if not streaming:
            try:
                usage = usage_of(json.loads(buffer or b"{}"))
            except ValueError:
                usage = None
            if usage:
                found.append(usage)
        elif buffer and (u := _event_usage(buffer)):
            found.append(u)
        if found:
            self.server.meter.record(*_merge(found))

    do_POST = _forward
    do_GET = _forward


def _event_usage(line: bytes) -> tuple[str | None, dict[str, int]] | None:
    text = line.strip()
    if not text.startswith(b"data:"):
        return None
    try:
        return usage_of(json.loads(text[5:].strip() or b"null"))
    except ValueError:
        return None


class _MeterServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, meter: Meter, upstreams: dict[str, str]) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.meter = meter
        self.upstreams = upstreams


@contextmanager
def proxy(meter: Meter, upstreams: dict[str, str] | None = None) -> Iterator[dict[str, str]]:
    """Run the proxy; yields the environment that points an agent at it."""
    server = _MeterServer(meter, upstreams or UPSTREAMS)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield {"ANTHROPIC_BASE_URL": f"{base}/anthropic", "OPENAI_BASE_URL": f"{base}/openai/v1"}
    finally:
        server.shutdown()
        server.server_close()


# ── pricing and effort ──────────────────────────────────────────────────────────────


class Price(BaseModel):
    """USD per million tokens.

    A cache price the table leaves out is unknown, not free: cache tokens it would have
    priced make the cost partial, like a model with no price. Write ``0`` for free.
    """

    input: float
    output: float
    cache_read: float | None = None
    cache_write: float | None = None


class Pricing(BaseModel):
    as_of: str  # the date the prices were checked
    currency: str = "USD"
    models: dict[str, Price]  # model id, or a prefix of one
    runner_per_minute: float = 0.0  # compute cost of the sandbox

    @field_validator("as_of", mode="before")
    @classmethod
    def _iso_date(cls, value: Any) -> Any:
        # YAML reads an unquoted ``as_of: 2026-12-18`` as a date, not a string: keep it,
        # in ISO form, so the table doesn't have to quote it.
        if isinstance(value, date):
            return value.isoformat()
        return value

    def price_for(self, model: str) -> Price | None:
        matches = [k for k in self.models if model == k or model.startswith(k)]
        return self.models[max(matches, key=len)] if matches else None


def load_pricing(path: Path) -> Pricing:
    return Pricing.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class Effort(BaseModel):
    """What one case or MR took: measured tokens, cost, time and iterations."""

    tokens: dict[str, Tokens] = Field(default_factory=dict)  # per model
    requests: int = 0
    refused_requests: int = 0  # calls the cap turned away
    seconds: float = 0
    commits: int = 0
    cost_usd: float | None = None
    cost_note: str = "not priced: no pricing file"
    pricing_as_of: str | None = None
    source: str = "measured"  # measured by Forge's proxy, or reported by the agent
    reported: dict[str, Any] = Field(default_factory=dict)  # the agent's own numbers, if any

    @property
    def total_tokens(self) -> int:
        return sum(t.total for t in self.tokens.values())


_CACHE_NAMES = {"cache_read": "cache reads", "cache_write": "cache writes"}


def _model_cost(tokens: Tokens, price: Price) -> tuple[float, list[str]]:
    """USD for one model's tokens, and the token kinds it used that have no price."""
    cost = 0.0
    missing: list[str] = []
    for field in _FIELDS:
        count, rate = getattr(tokens, field), getattr(price, field)
        if rate is None:
            if count:
                missing.append(field)
            continue
        cost += count * rate / 1_000_000
    return cost, missing


def effort(meter: Meter, seconds: float, commits: int, pricing: Pricing | None) -> Effort:
    out = Effort(tokens=dict(meter.models), requests=meter.requests,
                 refused_requests=meter.refused, seconds=round(seconds, 1),
                 commits=commits)  # fmt: skip
    if pricing is None:
        return out
    cost = pricing.runner_per_minute * seconds / 60
    unknown = []
    for model, tokens in meter.models.items():
        price = pricing.price_for(model)
        if price is None:
            unknown.append(model)
            continue
        priced, missing = _model_cost(tokens, price)
        cost += priced
        unknown += [f"{model} {_CACHE_NAMES[f]}" for f in missing]
    out.cost_usd = round(cost, 4)
    out.pricing_as_of = pricing.as_of
    out.cost_note = f"partial: no price for {', '.join(unknown)}" if unknown else "priced"
    return out
