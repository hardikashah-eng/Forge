# Farm incident triage and HIL recovery

Farm owns invocation, access, dispatch and build identity. This extension registers
no scheduled task. Call it on a new report, changed coverage, completed replay or
bench event. Use Python 3.12 with Forge installed. Install Forge's mcp extra for
vendor stdio probes. Run the examples from the checkout. All example data is synthetic.

## From a field report to a reproducible test

```sh
python -m forge.farm_triage examples/hil/issues drafts --catalog examples/hil/catalog.json
# Exit 2 means the sample still needs paired replay evidence.
python -m pytest drafts/cases
python -m forge.farm_triage examples/hil/issues drafts --catalog examples/hil/catalog.json --proofs proofs
```

The [Jira example](../examples/hil/issues/jira.json) includes a delayed night turn.
The [catalog](../examples/hil/catalog.json) says the original bench had a day turn,
measured inference time instead of observation age, lacked the matching requirement
and could not inject a camera delay. Farm records all three gaps. A missing inventory
(null) leaves uncertainty. An empty inventory is an explicit claim of absence.

Supply one JSON object per file. Use a separate inbox per originating project or repo
so source IDs stay unique. Import Jira issue exports with key and fields, GitHub
objects with number/title/body, or generic id/text/logs records. Comments and Jira
rich text nodes are read as data. Feed exports from your own authorized connectors.
To import an issue list using the [sanitized template](../.github/ISSUE_TEMPLATE/farm-field.md):

```sh
python tools/farm_inbox.py inbox < github-issues.json
python -m forge.farm_triage inbox drafts
```

Use explicit sanitized JSON like [turn.json](../examples/hil/inbox/turn.json) only
from a trusted upstream normalizer. A sanitization marker cannot validate credentials,
approval or truth. Never feed public issue content directly into a privileged runner.
For untrusted sources keep thresholds, controls and matched bench results in the trusted
catalog. Its match terms must select exactly one scenario and configuration. Include
build or configuration tags when the same scenario has multiple baselines.

Recognized evidence includes “observed age_ms=140 ms” or a separate log line
`OBS {"scenario":"turn-night","signals":{"age_ms":140}}`. Normalize units first.
For free prose, use [farm-field-regression](../skills/farm-field-regression/SKILL.md)
to identify evidence with provenance. Ambiguous matches and missing observations
remain open. The parser cannot infer an approved requirement or read arbitrary binary logs.
The MCP tool inspect_farm_issue previews the classification in memory.

### Artifacts and verification

Each case directory is keyed by incident and evidence digest. Rerunning identical
input reuses the generated files. Keep the complete open inventory in each input
snapshot. Summary files are content-addressed. Archive resolved reports separately.

| Output | Use |
|---|---|
| case.json, bench.json | Field inputs, control, requested signals, capabilities and rule |
| prepare.py | Read normalized replay JSON on stdin, check capabilities and select scenario and signal |
| check.py | Evaluate min, max or nearest-rank p99 against the supplied upper or lower bound |
| positive.json, negative.json and pytest file | Confirm detection of field failure and acceptance of the control |
| plan.json | Follow-up work, status and case key |
| summary-*.json | Resolved, regressed, unknown and pending evidence for this input set |

Each replay contains capabilities and samples, as in positive.json. Use
`python prepare.py < raw.json | python check.py` from a generated case folder.
Check exits 0 on pass, 1 on failure and 2 on incomplete coverage. Treat malformed
input and tool errors separately. Generated controls demonstrate the test only.

Farm can call `forge.farm_triage.batch(inbox, catalog, out, proofs=None, runner=run_pair)`.
Implement run_pair(case_key, incident) in the trusted worker. Deduplicate dispatch
by case key **and** build pair. Use the declared scenario and an approved fixture
registry, never payload-provided commands. Return None while pending or a Proof
with case_key, distinct failing_ref and fixed_ref, and failing and fixed replay
objects. Alternatively deliver that object as proofs/CASE_KEY.json.
The runner must attest matching hardware, timing, calibration, workload and build
provenance. Forge checks IDs and replay data but cannot authenticate their origin.

Require a failure on the old build and a pass on the new one. The next failing
candidate reopens the case as regressed. A missing capability blocks verification.
No script can supply a physical rig feature that is absent. Add a new approved
adapter for that fixture and re-run. Replay failure rate is regressed divided by
verified plus regressed in this batch. Always show assessed and unresolved counts
alongside it. No assessed cases gives null. This is not a fleet escape rate.

## Automatic recovery

```sh
python -m forge.hil_watch --pool lab --db lab.db --init examples/hil/pool.json
python -m forge.hil_watch --pool lab --db lab.db
```

The example is a historical snapshot at Unix second 1000. A live invocation must
inhibit writes to it. Preview it with plan_hil_recovery(snapshot, now_s=1000,
policy={"backlog":1}). Expect a drain, standby activation and one retry.
A product failure stays failed. See [pool.json](../examples/hil/pool.json).

Only a provisioned, isolated Farm service should use --apply. With a fresh snapshot,
SQLite mode atomically updates the reference state row and records the prior snapshot
and decision in audit. The attached scheduler must honor the decisions. Use a local
private database, never shared network storage. Feed a new revision with observed
and source_time set to actual acquisition time, including the latest probes, leases,
retry attempts and cooldowns. Preserve last_scale. All timestamps are Unix seconds.

For a distributed Farm bridge supply --endpoint https://farm.example/pools/lab
instead of --db, and a scoped FORGE_HIL_TOKEN in the environment. GET returns a
Pool. POST receives pool, expires and decision. Require TLS, scoped pool authorization,
atomic If-Match revision enforcement, lease and action validation, expiry enforcement,
durable audit and deduplication by Idempotency-Key. Respond with HTTP 200 and
{"pool":"lab","revision":2} for revision 1. Reject stale writes and re-read on
the next invocation. The bridge must validate destination profile and exclusivity
again at commit. No broker, queue purge, power-cycle or running job cancellation is
exposed. Run once per event or use --interval 10 for a resident worker. Three
consecutive transport errors exit with code 2. No service is started by installation.

Default policy (override with --policy JSON matching forge.hil.Policy):

- Pause on non-isolated, paused, future or older-than-30-second state.
- Drain a busy bench after three failed probes or a heartbeat over 60 seconds old.
  Quarantine after its lease clears. Release only to standby after cooldown and a
  fresh passing self-test following quarantine. Maintenance stays untouched.
- Activate one compatible tested spare after ten compatible jobs wait 120 seconds,
  or when an eligible retry lacks an alternate. Five-minute scale cooldown.
- Retry only explicitly safe terminal transport or worker-loss failures on a
  different healthy idle bench. Back off 30 then 60 seconds, at most two retries.
  Preserve product, safety and unclassified failures. Remove obsolete queue pins.
- Apply at most five actions per revision. Set paused in Farm to inhibit updates.
  GPU, sensor and model failures must never be mislabeled as transport failures.

## Live probes and trust boundaries

Operator configuration is executable configuration. Keep it outside writable repos
and agent inputs. Run from an isolated development host with least privilege.

```sh
python -m forge.drive_live /etc/farm/probes.json
python -m forge.bench_observe 1234 --count 10
```

Adapt [probes.json](../examples/hil/probes.json) using audited absolute executables
and a server-enforced read-only allowlist. Each stdio probe gets a 12-second timeout.
Probe failure produces unknown, never an automatic bench health verdict.

| Integration | Implemented boundary |
|---|---|
| [TRACE32](https://github.com/lauterbach-mirror/t32mcp) | trace32_get_status over stdio, use strict execution policy |
| [winIDEA](https://www.tasking.com/campaign/winidea-ai-kit/) | Operator-selected status tool must advertise readOnlyHint. Use a reviewed wrapper if absent. |
| [Nsight](https://docs.nvidia.com/nsight-systems/UserGuide/) | Local nsys sessions list JSON. Use forge.drive_copies separately on SQLite exports. |
| Compute Sanitizer | Version check only. Inspect pre-existing approved diagnostic captures. |
| Linux worker | Aggregate CPU, PID thread schedstat, available RAM, swap and thermal zones if exposed |

Annotations alone cannot enforce access. Do not grant arbitrary debugger, shell or
vehicle controls to a model. A session status cannot establish FSI or hypervisor
timing. Align vendor traces before concluding causality. Neither live Thor hardware
nor a production Farm bridge is required for the synthetic tests.

## Agent procedures

- [live-cpu-debug](../skills/live-cpu-debug/SKILL.md)
- [live-cross-layer-rca](../skills/live-cross-layer-rca/SKILL.md)
- [live-cuda-diagnostics](../skills/live-cuda-diagnostics/SKILL.md)
- [live-debug-session-manager](../skills/live-debug-session-manager/SKILL.md)
- [live-fsi-analysis](../skills/live-fsi-analysis/SKILL.md)
- [live-gpu-profiling](../skills/live-gpu-profiling/SKILL.md)
- [live-hil-experiment](../skills/live-hil-experiment/SKILL.md)
- [live-hypervisor-analysis](../skills/live-hypervisor-analysis/SKILL.md)
- [live-memory-analysis](../skills/live-memory-analysis/SKILL.md)
- [live-thermal-monitor](../skills/live-thermal-monitor/SKILL.md)
- [live-thread-analysis](../skills/live-thread-analysis/SKILL.md)
- [debug-session-replay](../skills/debug-session-replay/SKILL.md)
- [farm-bench-orchestration](../skills/farm-bench-orchestration/SKILL.md)
- [farm-field-regression](../skills/farm-field-regression/SKILL.md)
