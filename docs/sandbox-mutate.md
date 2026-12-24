# No network for mutation testing and the coverage map

`forge mutate` runs the PR's code once per mutant, and `forge coverage-map` runs it once
with a tracer. Both now run in the same sandbox as `forge tests run`
([sandbox-network.md](sandbox-network.md)): the tests get **no network**, setup reaches
the runner's package indexes only, the environment is an allowlist with secret-looking
names dropped, inherited descriptors are closed and temp files stay in the run's own
home.

## Options

Both commands take the options `forge tests run` takes, with the same defaults:

```bash
forge mutate --allow-exec --sandbox-user forge-sandbox --base origin/main --out mutation.json \
  --network isolated            # default; "open" is the old behaviour
  --setup-network allowlist     # default; "none" (fully offline) or "open"
  --setup-allow-host pkgs.corp.example
  --network-fallback auto       # default; "refuse" or "warn"

forge coverage-map --allow-exec --base origin/main --out coverage-map.json   # same options
```

- **No namespace here.** `refuse` runs nothing: the evidence is `n/a` and its `reason`
  says why. `warn` runs with the network open and marks the evidence `isolation: none`,
  which the scorecard shows as a local preview. `auto` refuses for a `--sandbox-user`
  run and warns otherwise, so a run on a laptop without `unshare` still works.
- **Same verdicts.** Isolation changes what the PR's code can reach, not which mutants
  are caught or which lines each test executes, unless a test needs the network; such
  a test fails at every mutant and at head alike, so it is never an oracle test.

## In the evidence

Mutation evidence and coverage maps carry the same `sandbox` record as test evidence:

```json
"sandbox": {
  "method": "userns",
  "tests_network": "none",
  "setup_network": "allowlist",
  "setup_hosts": ["files.pythonhosted.org", "pypi.org"],
  "loopback": "private",
  "note": null,
  "hosts_contacted": [],
  "hosts_denied": []
}
```

The configuration is part of the fingerprint; `hosts_contacted` and `hosts_denied` are
observations and are not. Files written before this record existed have no `sandbox`
key and keep their fingerprints. The coverage map that `forge mutate` collects during
its unmutated run carries the same record.

## Not covered yet

- The MCP tools `mutation_report` and `coverage_map` run on the caller's own machine as
  a local preview and still pass no network policy.
- `forge agent qualify`: the agent under qualification needs its model API, so its
  tests need a split between the agent's step (model API only) and the test step (no
  network). That is the next slice.
