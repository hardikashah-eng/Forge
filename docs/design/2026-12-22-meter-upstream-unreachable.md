# Metering proxy: answer 502 when the provider can't be reached

Status: **built** (bug fix). December 22, 2026.

No locked spec changes. No PR score, dimension or gate rule changes. What changes is what an agent under `forge agent qualify` sees when the model provider can't be reached, and how many requests its effort record counts.

## Problem

During qualification the agent's model calls go through `forge.meter`'s local proxy. `_Handler._forward` counted each call with `Meter.admit()`, then forwarded it with `urllib.request.urlopen`, catching only `HTTPError` (the provider answered with an error status). When there was no answer at all (DNS failure, connection refused, connection reset or closed before a status line, a timeout), `urlopen` raised `URLError`, `ConnectionResetError`/`RemoteDisconnected`, `TimeoutError` or another `http.client.HTTPException`, which escaped the handler:

- the agent's connection was dropped with no response (its client saw `RemoteDisconnected`), so it couldn't tell a provider outage from a broken proxy;
- a traceback went to the proxy's stderr;
- the call still counted against the case's request cap, although it never reached a model. With a request cap of 1, one refused connection made every later call get Forge's 429 "request cap reached".

Reproduced on `main` (25101e9) against a closed local port: first call dropped, second call 429, `requests == 1`.

## Fix

- The `urlopen` call moves into a private helper `_open` (so `_forward`'s cognitive complexity stays at 9, as on `main`), which catches `OSError` and `http.client.HTTPException` (after the existing `HTTPError` case, which still relays the provider's own error unchanged), calls the new `Meter.release()` to uncount the call, and answers **502** with a JSON body in the same `{"type": "error", "error": {"type", "message"}}` shape as the cap's 429, type `api_error`, message `forge: upstream <base URL> unreachable: <reason>`.
- `Meter.release()` (new, public, tested) takes one request off the count under the lock, never below zero. Refusals are not touched.
- The upstream scheme check now runs before `admit()`, so a misconfigured upstream isn't counted either.
- The 429 body is built by a shared private helper `_error`; its bytes are unchanged.

## What can change

- `Effort.requests` per case, and so `total_requests` in a qualification report, are lower when the provider was unreachable for some calls (they no longer count). Token counts and cost are unchanged: those calls returned no usage.
- An agent that hit an unreachable provider now gets a 502 it can retry, instead of a dropped connection, and its request cap isn't spent on those calls; a qualification run could get further, so case outcomes in such a run can differ.
- No PR scores, dimensions, Compliance tiers, approval rules or gate outputs change.

## Trade-offs and assumptions

- **Release, don't count separately.** The request cap bounds model use; a call that never reached a model uses none. The trade-off: an agent that loops on a dead provider is no longer stopped by the request cap, only by the case's time limit. That loop costs no tokens.
- **502, `api_error`.** Anthropic's and OpenAI's SDKs treat 5xx as retryable and read `error.message`. A dedicated type (e.g. `upstream_unreachable`) would be clearer to a human but unknown to SDKs.
- **Broad catch.** `OSError` covers `URLError`, resets and timeouts; `HTTPException` covers a malformed or missing status line. Only the `urlopen` call is inside the `try`.
- The message includes the configured upstream base URL (not the path or the request), which is set by the operator, not secret.

## Limits and follow-ups

- A failure **after** the provider's headers were relayed (a reset mid-stream) still ends the agent's connection; the status line is already sent, so a 502 is no longer possible. Usage seen before the break is not recorded either. A follow-up could record partial usage.
- An agent that disconnects while the proxy relays (`BrokenPipeError`) still logs a traceback on the proxy's stderr.

## Tests

`tests/test_meter_upstream.py` (5 tests). On `main` 4 fail and 1 passes (the guard that provider error answers are still relayed and counted):

- a refused connection answers 502 `api_error` with the reason and counts nothing;
- a provider that closes the connection without answering gets 502 and counts nothing;
- with a request cap of 1, two unreachable calls leave the cap for a real call, and the cap still refuses the next one;
- a provider's own error status (529) is relayed unchanged and counted;
- `Meter.release()` frees one admitted slot and never goes below zero.
