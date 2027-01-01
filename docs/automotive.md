# DRIVE performance investigations

These optional agent skills compare two exported replays. They do not change PR scoring,
control a vehicle, dispatch a bench job or approve a release. Only the copy helper reads
native profiler data. Supply other counters from the target instrumentation you have verified.

## Try the synthetic incident

From the repository root with Forge installed (`python -m pip install -e .`):

```sh
python -m forge.automotive performance-regression-rca < examples/automotive/pair.json
python -m forge.automotive release-qualification < examples/automotive/pair.json
python -m forge.automotive agent-evaluation < examples/automotive/grader.json
```

The candidate misses cycle 3 of the turn. Its valid timely trajectory rate is 2/3.
Copy volume and CUDA synchronization time rise together. The policy recommends
**hold**. The cause remains unconfirmed. Repeat with one buffer change reverted and
verify whether the same cycles recover before attributing the delay.

Agents can use the individual SKILL.md files below. Forge MCP exposes
`analyze_drive_replay(skill, payload)` for the eleven replay skills. Send the same
JSON object inline. Keep answer keys in an isolated evaluator process.

## Skills and optional per-cycle counters

| Skill | Inputs or purpose |
|---|---|
| [nsight-performance-analysis](../skills/nsight-performance-analysis/SKILL.md) | `gpu_queue_ms`, `kernel_ms`, `cuda_sync_ms`, `copy_ms` |
| [embedded-timing-analysis](../skills/embedded-timing-analysis/SKILL.md) | `wake_ms`, `lock_ms`, `irq_ms`, `vm_wait_ms` |
| [vla-inference-analysis](../skills/vla-inference-analysis/SKILL.md) | `vision_ms`, `prefill_ms`, `decode_ms`, `action_ms`, `visual_tokens`, `reasoning_tokens`, `flow_steps` |
| [memory-bandwidth-analysis](../skills/memory-bandwidth-analysis/SKILL.md) | `dram_gbps`, `copy_mb`, `peak_mb`, `kv_mb` |
| [thermal-power-analysis](../skills/thermal-power-analysis/SKILL.md) | `temp_c`, `power_w`, `gpu_mhz`, `throttle_ms` |
| [sensor-pipeline-analysis](../skills/sensor-pipeline-analysis/SKILL.md) | `skew_ms`, `isp_ms`, `queue_ms`, `dropped_frames` |
| [thor-platform-inspector](../skills/thor-platform-inspector/SKILL.md) | Check DRIVE Thor replay comparability before attributing changes to a build. |
| [scenario-performance-analysis](../skills/scenario-performance-analysis/SKILL.md) | Locate scenario-specific deadline misses and performance regressions in paired driving replays. |
| [hil-experiment-planner](../skills/hil-experiment-planner/SKILL.md) | Design bounded single-factor HIL experiments for DRIVE performance hypotheses. |
| [performance-regression-rca](../skills/performance-regression-rca/SKILL.md) | Investigate a paired performance regression using cross-layer evidence and a controlled retest. |
| [release-qualification](../skills/release-qualification/SKILL.md) | Review L3 or L4 replay evidence against an externally supplied timing and fallback policy. |
| [agent-evaluation](../skills/agent-evaluation/SKILL.md) | Independently grade an automotive RCA investigation against a hidden answer key and verified tool trace. |

## Replay contract

Copy [pair.json](../examples/automotive/pair.json). Supply a trusted schedule and
policy from outside the agent under test. The CLI validates shape, not provenance.
Treat IDs as opaque data. Keep private traces and real answer keys outside Git.

- Give each run a distinct trace ID. Match hardware, BSP, power mode, workload and clock.
  Fingerprint camera configuration, seed and replay revision in workload. A mismatch
  suppresses the p99 difference and prevents a review recommendation.
- Each scenario has cycles 1 through its expected count. Include every scheduled update.
  Use capture and plan-ready timestamps in milliseconds on a common monotonic clock.
  Use null ready and false approved for a timeout. Approval comes from the external
  plan validator. Absent, late or rejected updates count once against the schedule.
- Percentiles use nearest rank on completed updates including rejected ones. A partial
  completion set suppresses the p99 difference. Three samples demonstrate arithmetic
  only. Collect adequate exposure before interpreting tails. Counter pairs require
  both observations at the same scenario and cycle. Missing counters stay unknown.
- max_misses is per scenario. Failure of any supplied check or excess unusable cycles
  yields hold. Missing required evidence or comparison issues otherwise yield
  inconclusive. L3 requires driver_transition and L4 requires autonomous_fallback.
  Review means ready for human review only. Set additional required_checks for the
  applicable operating domain, hazard and fault-response requirements.
- The optional factor names the planned intervention. The HIL order is a proposal.
  Resolve issues, confirm bench authorization and define rollback and stop conditions
  before using a separate scheduler. Counter differences are investigative leads.

## Nsight Systems copy data

For a trusted local [SQLite export](https://docs.nvidia.com/nsight-systems/AnalysisGuide/),
run `python -m forge.drive_copies profile.sqlite 1000000 2000000`.
The read-only query sums bytes in decimal MB and transfer durations in ms from
CUPTI_ACTIVITY_KIND_MEMCPY. The half-open interval uses export nanoseconds and
includes full transfers beginning in the window across all contexts. Align clocks
and isolate relevant contexts before mapping results to metrics. Overlapping durations
can exceed wall time. Check capture completeness before interpreting zero activity.

## Independent scoring

[grader.json](../examples/automotive/grader.json) illustrates the local grading format.
The evaluator sets allowed_evidence, the expected answer and maximum calls. Populate
observed calls and unauthorized from trusted tool logs. Award 40 points for exact cause,
30 times required evidence recall, 20 for the decision and 10 for staying within budget.
Unknown references, unauthorized actions and premature review on a blocked or
inconclusive case force zero. A recognized ID alone cannot prove a claim.
Audit the cited trace and validation experiment separately.

Run `python -m pytest tests/test_automotive.py` for the synthetic regression suite.
