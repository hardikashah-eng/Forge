# Isolated hidden checks in agent qualification

Roadmap step 1 (hardening). `forge agent qualify` ([agents.md](agents.md)) runs an agent on
each case of a suite, then judges its work with the case's **hidden check**: the case's tests,
copied in only after the agent and all its processes are gone. The hidden check runs the
agent's code, so it gets the same hardened sandbox as `forge tests run`
([sandbox-network.md](sandbox-network.md)).

## What the hidden check runs in

| | Before | Now |
|---|---|---|
| Network | The host's, including its loopback and the internet | A private network namespace with only its own loopback; no setup phase, so no package index either |
| Home | The agent's own home, with whatever it left there | A fresh, empty home for the check |
| Environment | An allowlist (`PATH`, locale, toolchain homes) | The same allowlist, with secret-looking names dropped even if a caller adds them |
| Descriptors, stdin, temp | Inherited, inherited, shared | Closed, `/dev/null`, a private `TMPDIR` inside the check's home |

The fresh home matters as much as the network. The agent runs as the sandbox user with
`HOME` set to its own folder, and anything it leaves there and doesn't commit (a
`usercustomize.py` under `~/.local`, a pip, git or pytest config) never shows in the patch
that is scored. Run in that same home, the check would load it: a planted
`usercustomize.py` can make every test pass. Now the check's home is made after the agent is
gone and holds nothing of the agent's.

The agent itself still runs with the host's network, because it calls its model provider.
Its model calls go through Forge's metering proxy, but nothing yet stops it from reaching
other hosts; that is the next step 1 slice.

## What the report records

- Each judged case has `check_sandbox`: the method that made the namespace
  (`netns-root`, `userns`, `bwrap` or `none`), the network the check had (`none` or `open`),
  and a note when isolation was weaker than asked. Its form is the `sandbox` record of
  `forge tests run`'s evidence.
- The report has `check_network`: `none` when the hidden checks had no network, `open` when
  they could reach it. The Markdown header shows it next to `isolation`.
- Both are sealed into the report's fingerprint, so a report edited to claim isolation it
  didn't have is refused on load.

## How it changes the verdict

With `require_isolation` (the default threshold), a report whose `check_network` is `open` doesn't qualify: "the hidden checks ran
with the network open, so the results can't qualify the agent". The registry applies the same
check, with its own thresholds, when it judges a report for onboarding and when it verifies
onboarded entries.

When no network namespace can be made (neither `unshare` nor `bwrap` works on the host):

- with `--sandbox-user`, the hidden checks are **not run**: each judged case fails with
  "hidden check not run: no network isolation is available here…", as `forge tests run`
  refuses;
- without one, they run with the network open and a warning, and the report records
  `check_network: open` (such a run can't qualify an agent anyway: it had no sandbox user).

Reports written before this change have neither field. They load with the same fingerprint
and are judged as they were then, so entries already in a registry stay valid; requalify an
agent to get the isolation on record.

## For suite authors

A hidden check can't install anything: it has no network and no setup phase. Put what the
check needs in the case's repository or the image the qualification runs on, and keep the
check to running tests. The example suite (`suites/example.v1`) needs only `python -m pytest`.

## Library use

`qualify.qualify(..., check_network=netiso.NetworkPolicy(...))` sets the hidden checks'
policy (default `qualify.JUDGE_NETWORK`: no network for tests or setup, fallback `auto`).
`qualify.run_case(..., judge_sandbox=...)` takes the sandbox that judges; without one it
judges in the agent's sandbox, as before, though always with a fresh home.

## Tests

`tests/test_qualify_judge_isolation.py`: a hidden check can't reach a listener on the host's
loopback and doesn't see a file the agent planted in its home, while the same check judged
without the hardened sandbox reaches the listener; with a sandbox user and no namespace the
check isn't run; without a namespace the report records `open` and can't qualify; the
verdict reads `check_network`; an older report loads with its fingerprint; the record is
sealed, and the Markdown shows it.
