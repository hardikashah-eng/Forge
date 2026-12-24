# Setup relay: pass a half-close on instead of hanging up

Status: **built** (bug fix). December 24, 2026.

No locked spec changes. No score, dimension or gate rule changes. Only how `forge.netshim`'s setup relay (`127.0.0.1:3128` inside the sandbox's network namespace, relayed to Forge's package-index proxy) ends a connection changes.

## Problem

`netshim._pump` copied one direction of a relayed connection and, when that direction ended, called `shutdown(SHUT_RDWR)` on **both** sockets. So the first end-of-stream in either direction killed the other direction too.

A client that sends its request and then shuts down only its write side, as `nc -N` does or as any client that calls `shutdown(SHUT_WR)` after its request does, still expects the reply. Through the relay it got nothing: the relay saw the client's end-of-stream, hung up on the proxy before the proxy answered and closed the client's read side. Reproduced on `main` with the real `IndexProxy`:

```text
printf 'CONNECT blocked.example:443 HTTP/1.1\r\n\r\n' | nc -N 127.0.0.1 <relay port>
main:   (nothing)
fixed:  HTTP/1.1 403 Forbidden
```

The same happens the other way round: once the upstream half-closed, anything the client still sent was dropped.

## Fix

- `_pump(src, dst)` copies `src` to `dst` until `src` ends, then calls `dst.shutdown(SHUT_WR)`, passing the half-close on. The other direction keeps running. Only an error (reset, broken pipe) still tears both directions down with `SHUT_RDWR`, so the other pump stops too.
- A new private `_relay_connection(client, upstream)` runs the reply direction in a thread and the request direction in its own thread, waits for both and then closes both sockets. Before, the sockets were only shut down and were left for the garbage collector to close.
- `_serve_relay` starts one `_relay_connection` thread per accepted connection instead of two `_pump` threads.

## What can change

- Setup steps (`--setup-net allowlist`) whose client half-closes now get the proxy's answer (a `200`, or a `403`/`405`/`502` refusal) instead of an empty reply. Clients that never half-close (pip, npm, cargo, go, curl) behave as before.
- No score, dimension, gate, evidence field or report output changes. The proxy's allowlist, and what it records as contacted or denied, are untouched.

## Trade-offs and assumptions

- A connection now stays open while one side has half-closed and the other hasn't finished. Before, it was cut at once. With Forge's own proxy on the other end this changes nothing in practice: `netiso._relay` closes both of its sockets as soon as either side ends, and it has its own 30 s / 120 s timeouts. That proxy-side behaviour is unchanged here (`netiso.py` is out of scope), so a half-closed client can get the proxy's `CONNECT` answer but not use the tunnel afterwards.
- `netshim.py` stays standard library only; nothing new is imported.

## Tests

`tests/test_netshim_half_close.py` (6 tests): a client that half-closes still gets the reply; an upstream that half-closes still gets the client's later data; an ordinary request and close still work; `_relay_connection` closes both sockets when both directions are done; a refused `CONNECT` through the real `IndexProxy` reaches a half-closing client (the proxy's reply is held until the half-close arrives, so the order isn't a race); `nc -N` gets the reply (skipped where `nc` has no `-N`). On `main`, 5 fail (4 on the bug, 1 because `_relay_connection` doesn't exist) and the plain request/close test passes.

## Follow-ups

- `#159` reworks netshim's option parsing (lines below these); the two changes don't touch the same lines.
- The proxy's own `_relay` could forward half-closes the same way, so a half-closing client could also use the tunnel. That is in `netiso.py` and belongs in its own PR.
