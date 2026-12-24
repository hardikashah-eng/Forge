# No network in the test sandbox

`forge tests run` runs code the PR controls: the PR's product code, under the target
branch's tests. Since FRG-17 that code runs with **no network**, and with nothing in its
environment worth stealing. This page says what is in force, how to change it, and what
the evidence records. The design is in
[design/2026-12-21-sandbox-network-isolation.md](design/2026-12-21-sandbox-network-isolation.md).

## What a run gets

| | Setup (install dependencies) | Tests |
|---|---|---|
| Network | Package indexes only, through Forge's proxy (`CONNECT` to listed hosts on port 443) | None: a private namespace with only its own loopback |
| Host loopback (`127.0.0.1` listeners on the runner) | Not reachable | Not reachable |
| Environment | Allowlist (`PATH`, `LANG`, toolchain homes, `HOME`, `CI`…); secret-looking names dropped even if added | Same |
| File descriptors | Only stdin (`/dev/null`), stdout and stderr | Same |
| Temp files | `TMPDIR` inside the run's own home, mode 0700 | Same |

The package indexes per runner are `pypi.org` and `files.pythonhosted.org` (pytest),
`registry.npmjs.org` (jest, vitest), `proxy.golang.org` and `sum.golang.org` (Go),
`index.crates.io` and `static.crates.io` (Rust). Go and Rust now fetch their modules in
setup (`go mod download`, `cargo fetch`), because the tests can't.

## Options

```bash
forge tests run --allow-exec --sandbox-user forge-sandbox --base origin/main --out tests.json \
  --network isolated            # default; "open" is the old behaviour
  --setup-network allowlist     # default; "none" (fully offline) or "open"
  --setup-allow-host pkgs.corp.example --setup-allow-host '*.corp.example'
  --network-fallback auto       # default; "refuse" or "warn"
```

- A private index, or Git dependencies, need their hosts added with `--setup-allow-host`.
  Only port 443 and `CONNECT` are allowed; a name that resolves to a private address is
  refused even if listed.
- **Fallback.** The namespace is made with `sudo unshare --net` when there is a sandbox
  user, otherwise with an unprivileged `unshare --user --net` or `bwrap --unshare-net`.
  Each is tried for real, because Ubuntu 24.04's AppArmor restriction can refuse an
  installed `unshare`. If none works: `refuse` doesn't run the PR's code (the gate blocks,
  as for any run that couldn't happen); `warn` runs it with the network open and marks the
  evidence `isolation: none`, which the gate treats as untrusted (review). `auto` refuses
  for a `--sandbox-user` run, the only kind the gate trusts, and warns otherwise, so a local
  run on a Mac still works and is still labelled untrusted.
- `--network open --setup-network open` restores the old behaviour exactly; the evidence
  then says so.

## In the evidence

Each run carries a `sandbox` record:

```json
"sandbox": {
  "method": "netns-root",
  "tests_network": "none",
  "setup_network": "allowlist",
  "setup_hosts": ["files.pythonhosted.org", "pypi.org"],
  "loopback": "private",
  "environment": "allowlist",
  "inherited_fds": "closed",
  "private_tmp": true,
  "note": null,
  "hosts_contacted": ["files.pythonhosted.org", "pypi.org"],
  "hosts_denied": []
}
```

The configuration is part of the evidence's fingerprint; `hosts_contacted` and
`hosts_denied` are observations and, like timings, are not. Evidence written before this
record existed has no `sandbox` key and keeps its fingerprint.

## Not covered yet

- `forge agent qualify` still runs with the network open (the agent under qualification
  needs its model API). `forge mutate` and `forge coverage-map` run in this sandbox
  ([sandbox-mutate.md](sandbox-mutate.md)).
- The sandbox user can still read world-readable files on the runner; network isolation
  stops it sending them anywhere during the tests, not reading them.
- Without a sandbox user, a process the tests leave behind after a timeout isn't killed.
- Setup runs the PR's build code (build backends, `postinstall` scripts) with the index
  allowlist, so in principle it could publish what it can read to a package index under
  an attacker's account. No token is there to publish; use `--setup-network none` (and
  dependencies already on the runner) to close this completely.
