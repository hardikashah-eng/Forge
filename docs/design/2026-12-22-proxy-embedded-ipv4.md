# Setup proxy: judge the IPv4 address inside an IPv6 one

Follow-up to [sandbox network isolation](2026-12-21-sandbox-network-isolation.md) (FRG-17).

## Problem

The setup proxy (`netiso.connect_public`) connects to an allowlisted package index only if
every address the name resolves to is public. It asked `ipaddress`'s `is_global`, which
judges the IPv6 address as a whole. Two kinds of IPv6 address carry an IPv4 address in their
last 32 bits and come out "global" whatever that IPv4 address is (checked on Python 3.12.3 and 3.13):

| Address | Carries | `is_global` on `main` |
|---|---|---|
| `64:ff9b::7f00:1` (NAT64, RFC 6052) | 127.0.0.1 | True |
| `64:ff9b::a9fe:a9fe` | 169.254.169.254 (cloud metadata) | True |
| `::7f00:1` (IPv4-compatible, deprecated) | 127.0.0.1 | True |

On an IPv6-only runner with DNS64/NAT64, a name whose A record is private comes back as
`64:ff9b::<private>` and the gateway translates the connection to that private address, so
the check that is meant to keep setup off loopback, metadata and private networks passed.

## Change

A new predicate `netiso.is_public_address` replaces `is_global` in `connect_public`:

- IPv4-mapped (`::ffff:a.b.c.d`) and NAT64 well-known prefix (`64:ff9b::/96`) addresses are
  public only if the IPv4 address they carry is (`IPv4Address.is_global`).
- IPv4-compatible addresses (`::/96`, deprecated by RFC 4291) are never public; `::` and `::1`
  were already refused.
- Everything else is judged by `is_global`, as before.

## What can move

Only the sandboxed test run's setup phase with `setup="allowlist"`: a package-index name
resolving to one of the addresses above is now refused (`hosts_denied`), so setup can fail
where it used to connect. That can change test evidence and, through it, Compliance's
test findings for that run. No score formula, dimension or gate rule changes.

## Trade-offs and assumptions

- IPv4-mapped addresses (`::ffff:a.b.c.d`) were already judged by the IPv4 address they
  carry on Python 3.12.3 and 3.13; the predicate does the same explicitly, so nothing moves
  for them there.
- Only the NAT64 well-known prefix is unwrapped. A network-specific NAT64 prefix can't be
  recognised from the address alone; the local-use prefix `64:ff9b:1::/48` is already not
  global. 6to4 (`2002::/16`) and Teredo stay refused as before.
