# Setup proxy: clients that stall, hang up or send too much

Status: **built** (bug fix). December 24, 2026.

No locked spec changes. Scores, gate rules and every scoring dimension are unchanged.

## Problem

`netiso.IndexProxy._handle` serves each `CONNECT` the sandboxed setup step sends to Forge's
package-index proxy. It assumed every client sends a complete, small request and stays
connected until the tunnel starts. When one didn't, the handler thread raised, and
`socketserver` printed a full Python traceback ("Exception occurred during processing of
request") into the `forge tests run` log, which reads as a Forge crash:

- **Oversized request head.** The proxy reads at most 8192 bytes of headers. A request
  with a valid `CONNECT index:443` line and more header bytes than that, with no blank
  line yet, still matched the request-line pattern. The proxy opened the upstream
  connection, answered `200 Connection established`, then failed with `IndexError` while
  looking for the bytes after the blank line. The upstream socket was never closed, and
  the host was recorded under `hosts_contacted` though no tunnel ever ran.
- **A client that never finishes its request.** The read timeout (30 s) raised
  `TimeoutError` out of the handler: a traceback, and nothing in `hosts_denied`.
- **A side that hangs up before the tunnel starts.** `BrokenPipeError` from sending the
  `200`, the refusal (`403`, `405`, `502`), or the bytes a client sent ahead of the `200`
  left a traceback and, in the last two cases, an open upstream socket.

Reproduced on `main` with the new tests below: the oversized head gets `200` and one
upstream connection, the stalled client leaves `hosts_denied` empty, and the three
hang-up cases raise `BrokenPipeError` in the handler.

## Change

- The head is read by a small helper. If it reaches 8192 bytes without the blank line,
  the proxy answers `431 Request Header Fields Too Large`, records
  `request head over 8192 bytes` in `hosts_denied`, and connects to nothing.
- An `OSError` while reading the head (the timeout, a reset) is recorded as
  `incomplete request (<error>)` in `hosts_denied` and ends the request quietly.
- Sending a refusal to a client that already left is ignored; the refusal is still
  recorded, as before.
- If sending the `200` or the early bytes fails, the upstream socket is closed and the
  request ends. The host stays in `hosts_contacted`, since the connection was made.
- The read timeout and the head limit are now module constants (`CLIENT_TIMEOUT`,
  `MAX_HEAD`) with the same values, so a test can shorten the timeout.

Nothing changes for a well-formed request: the allowlist, port and address checks, the
status lines and the relay are the same.

## Tests

`tests/test_proxy_client_errors.py` drives `IndexProxy` over its Unix socket with a
stand-in upstream (socket pairs), so it needs no network namespace. It records anything
the handler raises (in place of the printed traceback) and waits for each request to
finish. Five cases fail on `main` (oversized head, stalled client, upstream gone, and a
refusal to a client that already left, for a non-`CONNECT` request and a denied host);
two pass on both and guard the ordinary tunnel and a client that hangs up mid-request.
The hang-up cases are deterministic: the client connects, sends and closes before the
proxy starts serving.

## What could move

- `hosts_denied` in the test evidence's `sandbox` record can now hold
  `request head over 8192 bytes` and `incomplete request (…)`. These are observations,
  outside the evidence fingerprint, like the existing `not CONNECT: …` entries.
- `hosts_contacted` no longer lists a host for an oversized request that never reached
  it.
- `forge tests run` logs lose the tracebacks above. No score, gate or posted scorecard
  changes.

## Trade-offs and limits

- 431 is sent even when the oversized request isn't a `CONNECT` or names a host outside
  the allowlist; the size is checked first because a request that wasn't read whole
  can't be judged. Either way nothing is connected.
- A client that stalls is recorded as denied, though it never asked for a host. The entry
  says what happened rather than naming a host, as `not CONNECT: …` already does.
- Errors inside the relay itself were already handled by `_relay` and are unchanged.
