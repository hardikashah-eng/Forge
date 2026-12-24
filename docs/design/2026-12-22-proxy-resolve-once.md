# Setup proxy: connect to the addresses it checked

Status: **built**. December 22, 2026. A bug fix to the sandbox's setup proxy
([2026-12-21-sandbox-network-isolation.md](2026-12-21-sandbox-network-isolation.md)).

## Problem

During setup with `--setup-network allowlist`, Forge's `IndexProxy` accepts `CONNECT host:443`
for allowlisted names and opens the upstream connection with `netiso.connect_public`. That
function resolved the name, refused it if any address was not public, and then called
`socket.create_connection((host, port))`, which **resolved the name a second time** and
dialled whatever that answer said.

A name whose DNS answers with a public address first and a private one next (DNS rebinding,
or simply a short TTL that changes between the two lookups) passed the check and was then
dialled on the second answer: the host's loopback, a link-local metadata service or a
private network. The design promise "refuses any name that resolves to a non-public
address" did not hold for the address actually used. Reaching it needs an allowlisted name
whose DNS the attacker controls, which is most plausible with `--setup-allow-host` extras
or `*.suffix` entries.

## Fix

`connect_public` resolves once, checks every address in that answer, then dials those same
addresses in order (as `create_connection` does), with the same 15-second timeout. It
raises the last connection error if every address refuses, `OSError` if the answer is
empty, and `PermissionError` (unchanged) if any address is not public. The signature, the
`Connector` type and every caller are unchanged.

## Tests

`tests/test_netiso_resolve_once.py` stands in a resolver and a socket class (no real
network: "public" addresses are redirected to a loopback listener). On `main`, four of its
seven tests fail: a rebind to loopback is dialled on loopback, a rebind to the metadata
address is dialled, an empty answer is not reported as such, and a `CONNECT` through
`IndexProxy` tunnels to the rebound address.

## What can change

- No score, gate, scorecard field or fingerprint. The proxy only runs during sandboxed
  setup in `forge tests run`.
- Setup that relied on a name re-resolving to a different public address between the two
  lookups now uses the first answer. Hosts listed in `hosts_contacted` are unchanged.

## Trade-offs

- Dialling the checked IP keeps TLS correct: the client inside the sandbox does TLS through
  the tunnel and sends the name itself (SNI and certificate checks are the client's).
- The check still uses Python's `ipaddress.is_global`. Addresses it calls global but that a
  host could route locally (the NAT64 prefix `64:ff9b::/96`, deprecated IPv4-compatible
  `::a.b.c.d`) are out of scope here; see follow-ups.

## Follow-ups

- Consider refusing `64:ff9b::/96` and `::/96` explicitly in the proxy.
