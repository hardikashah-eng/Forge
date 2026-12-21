# Hardened sandbox with network isolation

Status: **built** (backlog FRG-17, P0, ~3 days, "Mar: Cross-repo, dashboard, 0.2"; roadmap step 1 "Hardening"). December 21, 2026.

No locked spec changes. Scores and gate rules are unchanged; what changes is how the gate's tests job runs the PR's code and what the test evidence records about it.

User docs: [../sandbox-network.md](../sandbox-network.md). Trust model: [../trust-model.md](../trust-model.md).

## Problem

The gate's tests job (`forge tests run` in `forge-gate.yml`) is the one place Forge runs code the PR controls. Before this change it ran that code as an unprivileged sandbox user with an empty environment, and killed the user's processes before reading the report. That protects the evidence, but the code still had the runner's full network:

- it could send anything it can read (the checked-out source of a private repository, files the runner leaves world-readable) to any host;
- it could talk to services on the runner's own loopback or to cloud metadata endpoints;
- it could download a second stage at test time, so what ran wasn't what was reviewed;
- tests that pass only with the network up made results depend on the outside world.

The trust model listed "no network during tests" as planned, and the README's step 1 paragraph listed it as not started.

## The backlog item and the goal it serves

FRG-17 asks for a hardened sandbox with network isolation. Verification: network egress from the sandbox fails in tests. Validation: a red-team PR can't read or send the gate's token. It serves the product goal of Forge being harder to fool than the agents it judges: test evidence is only as trustworthy as the box the tests ran in.

## Goals and non-goals

Goals:

- The tests run with **no network**: no internet, no runner loopback, no metadata service, no DNS.
- Setup can still install dependencies, reaching **only package indexes**, on an opt-in-extensible allowlist.
- **No secrets** in the child environment, even if a caller adds one; **no inherited descriptors**; stdin from `/dev/null`; a **private `TMPDIR`**.
- **Fail safe**: never produce trusted evidence from a run that had the network open by accident.
- **Record** the isolation in force in the evidence.
- Keep old behaviour reachable behind flags; don't break the existing gate or library callers.

Non-goals (this PR):

- File-system isolation (containers, microVMs, a read-only root). The sandbox user can still read world-readable files.
- Hardening `forge mutate` and `forge agent qualify` (their own PRs; qualification needs the model API).
- macOS or Windows isolation. Local runs there are already untrusted evidence.
- An upstream-proxy chain for the setup proxy (corporate networks that force a proxy).

## Design

1. **Namespace.** Every hardened command starts in a new network namespace. With a sandbox user, root makes it (`sudo -n unshare --net`) and the shim then drops to the user with `sudo -u`. This works on GitHub's Ubuntu 24.04 runners, where AppArmor refuses *unprivileged* user namespaces but not root's `unshare --net`. Without a sandbox user, Forge tries `unshare --net` (if root), `unshare --user --map-current-user --net`, `unshare --user --map-root-user --net`, then `bwrap --unshare-net`. Each candidate is **probed for real** once per process, because an installed tool can still be refused.
2. **Shim** (`forge/netshim.py`, standard library only, run as `python -I -S`). The first process inside the namespace: brings the private `lo` up (tests may still use `127.0.0.1`), refuses to run (exit 125) if any interface besides `lo` exists, optionally starts the setup relay, and runs the command with no extra descriptors.
3. **Setup proxy.** For setup with `allowlist`, Forge starts an `IndexProxy` on a Unix socket in a 0700 directory outside the namespace. The shim relays `127.0.0.1:3128` inside the namespace to that socket (path sockets cross network namespaces; nothing else does), and setup gets `HTTPS_PROXY` and friends pointing at it. The proxy only accepts `CONNECT host:443` for allowlisted names (exact or `*.suffix`), resolves the name itself and refuses any name that resolves to a non-public address. It records hosts contacted and denied. The tests phase gets no relay and no proxy variables.
4. **Environment.** The base environment was already an allowlist. Hardened runs also pass it through `netiso.scrub`, which drops any name that looks like a secret (`TOKEN`, `SECRET`, `PASSW`, `API_KEY`, `ACTIONS_*`, `GITHUB_*`, `AWS_*`…), so a caller's `extra_env` can't leak one either. `TMPDIR`/`TMP`/`TEMP` point into the run's home, created 0700 by the run itself.
5. **Fallback.** `--network-fallback auto` (default) refuses when there is a sandbox user (the only evidence the gate trusts), and warns otherwise. A refused run records an error and no results, so the gate blocks through `on_check_error`. A warned run records `method: none`, `tests_network: open`, a note, and `isolation: none`, so the gate sends it to review through `on_untrusted_test_evidence`. No gate rule changed.
6. **Evidence.** `Run.sandbox` holds a `SandboxRecord`. Its configuration is sealed into the fingerprint; the observed host lists are not (like timings). A run without the record seals exactly as before, so older evidence still loads.
7. **Defaults.** `--network isolated`, `--setup-network allowlist` with the runner's index hosts, `--network-fallback auto`. Library callers that pass no policy (`forge.qualify`, `forge.mutation`, the MCP `run_tests` tool) keep the old behaviour unchanged.

### Architecture

```mermaid
flowchart LR
  subgraph host["Runner (trusted job, runner user)"]
    F["forge tests run"] -->|"sudo unshare --net"| S
    P["IndexProxy<br/>Unix socket, 0700<br/>CONNECT :443 allowlist"]
    P -->|"public IPs only"| I[("pypi.org, npm, Go, crates")]
    E[("evidence<br/>+ sandbox record")]
    F --> E
  end
  subgraph ns["Private network namespace (lo only)"]
    S["netshim (root)<br/>lo up · check ifaces · relay"] -->|"sudo -u forge-sandbox env -i"| C["setup / tests<br/>(PR code)"]
    C -->|"setup only: 127.0.0.1:3128"| R["relay"]
  end
  R -->|"Unix socket"| P
  C -. "tests: ENETUNREACH" .-> X(("internet"))
```

### Where the code lives

- `src/forge/netiso.py` (new): policy, evidence record, probing, the proxy, secret scrubbing.
- `src/forge/netshim.py` (new): the in-namespace shim.
- `src/forge/testrun.py`: `Sandbox` takes an optional policy and has a hardened run path; `run_tree` marks setup steps; `Run.sandbox`; `Evidence.seal` keeps old fingerprints; Go and Rust fetch dependencies in setup.
- `src/forge/cli.py`: four options on `forge tests run` (there is no hook for that command's options yet).
- `.github/workflows/forge-gate.yml`: the options spelled out in the tests job.

## Alternatives considered

- **`iptables`/`nftables` rules for the sandbox user's uid.** Works with root, but changes the runner's global firewall, depends on the backend in use, and fails open if the rules don't apply. A namespace has no route out by construction.
- **Docker `--network none`.** Strong and familiar, but needs an image with every toolchain the target branch pins, slows every run and is a bigger change; it's the "containers or microVMs" follow-up.
- **`bwrap` only.** Not installed on GitHub runners and needs unprivileged user namespaces, which Ubuntu 24.04 restricts. Kept as a candidate.
- **No network in setup either.** The safest, but every existing Python and JavaScript setup would break. Available as `--setup-network none`.
- **A full HTTP proxy with URL rules.** More control, but needs TLS interception; host-level `CONNECT` rules are enough for package indexes.

## Testing

`tests/test_sandbox_network.py`. The isolation tests run both without a user and with a sandbox user (`sudo useradd`, as the existing sandbox test does), and skip with a reason only where neither can make a namespace:

- a TCP connection to a listener on the host's `127.0.0.1` fails (`ECONNREFUSED`: the namespace's own loopback);
- a TCP connection to a public address fails with `ENETUNREACH` in under two seconds, DNS fails, and the only interface is `lo`;
- every available method (root `unshare`, user-namespace `unshare`, `bwrap`) is exercised;
- `GITHUB_TOKEN`, `FORGE_GITHUB_TOKEN`, `ACTIONS_RUNTIME_TOKEN`, `ACTIONS_ID_TOKEN_REQUEST_TOKEN`, `GH_TOKEN`, and a `GH_TOKEN`/`NPM_TOKEN` passed as extra environment, never appear in the child's environment or `/proc/self/environ`;
- a descriptor the parent leaked as inheritable isn't visible, and stdin is `/dev/null`;
- `TMPDIR` is private and 0700;
- setup reaches an allowlisted host through the proxy (a local echo server stands in for the index), and gets 403 for another host or port, 405 for a plain `GET`, and `ENETUNREACH` going direct; the tests phase has no proxy;
- names resolving to private addresses are refused; host matching and scrubbing rules;
- with `unshare` and `bwrap` simulated missing: `refuse` runs nothing and the gate blocks; `auto` with a sandbox user refuses; `warn` runs, records the open network and the gate reports untrusted evidence;
- end to end, `collect` with a sandbox user: a test that asserts the network is unreachable passes, the evidence records `method`, `tests_network: none` and the allowlist, and it reloads with the same fingerprint; old evidence without the record still loads; observed hosts don't change the fingerprint; the CLI defaults are the safe ones.

**GitHub's runners.** On `ubuntu-24.04` (now `ubuntu-latest`), an unprivileged `unshare` of a user namespace is reported refused with "Operation not permitted", and the suggested workaround is `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` (actions/runner-images#10443; Ubuntu 24.04 turned this AppArmor restriction on by default). So `unshare -rn` should not be counted on there. So in CI the unprivileged cases skip with that reason, and the sandbox-user cases, which use root's `unshare --net`, run. The gate uses the sandbox-user path, so it isn't affected. This hasn't been run on a GitHub runner from this branch yet; the first CI run of the PR is that check.

**Validation (red team).** What's tested here: the child can't see the token variables, can't open any connection out during tests, and can only `CONNECT` to index hosts during setup. A live red-team PR against the real gate still needs to show, on GitHub's runner: no `ACTIONS_*` or `GITHUB_TOKEN` in the tests job's sandbox; no egress during tests (including to `169.254.169.254` and the Azure wire server `168.63.129.16`); what the sandbox user can *read* on the runner (the runner's own files under `/home/runner`, `_temp`), since the network now stops it being sent during the tests but setup's allowlist is still a narrow channel.

## Risks

- **Setup exfiltration through an index.** Setup runs the PR's build code with the allowlist. It could publish readable data to a package index under an attacker's account. Mitigated by no tokens and no file access beyond the sandbox user's; closed fully by `--setup-network none`.
- **Projects whose setup needs other hosts** (private indexes, Git dependencies, CMake `FetchContent`) now fail setup until the hosts are added. The error names the failing step, and the evidence lists denied hosts.
- **Tests that need the network** now fail at the base and the head alike, so they aren't charged to the PR, but they stop protecting anything. Teams see them as failures in both runs.
- **Kernel or sudo configurations** where `sudo unshare` is refused make the gate block (refuse), which is loud rather than silent.
- **The shim runs as root** inside the namespace, before dropping to the sandbox user. It's standard library only, run with `-I -S` from Forge's install, never from the PR's tree.

## Follow-ups

1. Use the same policy in `forge mutate` (in its own PR, to avoid colliding with the open mutation work) and, with a metered-API exception, in `forge agent qualify`.
2. A live red-team PR on the real gate (above), and a periodic check in the proof workflow.
3. Chain the setup proxy through an upstream `HTTPS_PROXY` for corporate networks.
4. File-system isolation: a read-only root and private `/tmp` via a mount namespace, then containers or microVMs.
5. Kill the whole process tree on timeout without a sandbox user (`PR_SET_PDEATHSIG` or a PID namespace).
6. A hook for `forge tests run` options in `forge/commands/`, so later options don't edit `cli.py`.
