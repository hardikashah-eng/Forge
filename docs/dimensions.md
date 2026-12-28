# Adding a scorecard dimension

The built-in dimensions (listed by `forge` MCP `list_dimensions`, specs in `spec/scoring/`) are defined in the same format any team can use to add its own. A regulatory requirement such as ISO 26262, MISRA, ASPICE, GDPR or export control is one YAML file, plus a collector if it needs a signal Forge doesn't already measure.

A custom dimension behaves like a built-in one. It appears on every PR's scorecard, gates on its own, aggregates across repos, takes part in agent comparison, and is part of the verdict fingerprint.

---

## 1. Where dimensions live

```text
dimensions/                  # shipped with Forge
  builtin/                   # the built-ins, same format (added with the scorer code)
  examples/iso26262.yaml     # a regulatory example to copy
.forge/dimensions/           # in the repo being scored
  iso26262.yaml              # your own dimensions, reviewed like the profile
```

Adding a dimension means adding a file under `.forge/dimensions/` through a reviewed PR. Only `status: active` dimensions are scored; removing the file, or setting `status: disabled` (or `proposed`), turns it off. Forge reads these files from the **target branch**, like the policy, so a PR can't add, change or switch off the dimension that judges it. A file that doesn't parse, or reuses a built-in id, blocks (policy `on_check_error`). Check files before merging with `forge dimensions check`. No Forge code changes are needed unless you add a new collector (section 4).

---

## 2. Dimension file format

```yaml
id: iso26262                     # unique, lowercase; shown on the scorecard
title: ISO 26262 evidence
version: 1                       # bump when you change the meaning
status: active                   # active | proposed | disabled
owner: hardik
reviewed: 2026-12-17

applies_to:                      # the dimension is skipped when nothing matches
  profile_min_criticality: 0.8   # only units the profile scores 0.8 or higher
  paths: ["src/**"]
  languages: [cpp, c]

direction: higher_is_better      # or lower_is_better

scoring:
  method: weighted               # weighted (anchors) or penalty (100 minus points)
  signals:
    - id: requirement_trace
      collector: requirement_ids         # which collector measures it
      params: { pattern: "REQ-[0-9]+", source: [pr_description, commits, code_comments] }
      good: 1.0                          # share of changed critical units traced to a requirement
      bad: 0.0
      weight: 0.35
    # ...

gates:
  block_below: 50
  review_below: 80

aggregate: min                   # across a multi-repo change set: min | max | sum | weighted_mean
```

### Two scoring methods

- **`weighted`**: signals are normalized between `good` and `bad` anchors and weighted, exactly as in [scoring.md](scoring.md).
- **`penalty`**: start at 100 and subtract points for each finding, as Compliance does in [compliance.md](compliance.md). This suits rule-based regulations: one finding is one violation.
  A signal costs its `points` (default 10) per violation. For `pattern` a violation is a matching line, for `file_present` a required file the PR didn't change, and for `requirement_ids` a changed unit with no requirement ID; a count (`call_graph`, `diff_stats`, `history`, `profile_criticality`) costs `points` per unit counted. Each signal shows the points it cost.

Both are deterministic, and both use the same fixed-point arithmetic and single rounding step as the built-ins.

---

## 3. Built-in collectors

A signal names a **collector**, a deterministic function that measures one thing and returns a number or a list of findings. These ship with Forge:

| Collector | Returns | Built |
|---|---|---|
| `profile_criticality` | Highest criticality of the changed units, from the reviewed profile | ✅ |
| `diff_stats` | Lines (`metric: lines`) or files (`metric: files`) changed | ✅ |
| `history` | Commits (`metric: churn`), bug-fix commits (`bugfix`) or reverts (`reverts`) touching the units before the base, over `days` | ✅ |
| `requirement_ids` | Share of changed units linked to requirement IDs matching `pattern`, in commit messages (`commits`) or the unit's added lines (`code_comments`) | ✅ (not `pr_description`) |
| `file_present` | 1 when the PR also changes a file matching `require_changed` (or nothing required it) | ✅ |
| `pattern` | One finding per added line matching `pattern` (`points` each, for `penalty` scoring) | ✅ |
| `call_graph` | From the resolved Python call graph: the most direct caller files (`metric: callers`), the widest reach through any chain of calls (`reach`, the default), the most units called (`calls`), or new module dependencies (`new_edges`, one finding each) ([call-graph.md](call-graph.md)) | ✅ (Python) |
| `coverage` | Coverage of changed lines, from the recorded CI report | ⬜ |
| `test_results` | New failures, flaky tests and tests touched, from recorded CI results | ⬜ |
| `rule_pack` | Findings from a standards rule pack (clang-tidy, ruff, ast-grep, …) | ⬜ |
| `reviewers` | Approvals from required roles or CODEOWNERS groups, taken from the PR record | ⬜ |
| `command` | Any command that prints `{"value": n}` or `{"findings": [...]}` as JSON | ⬜ |

A signal whose collector isn't built yet is reported as not measured. Weights are rescaled over the signals that were measured; when more than half the weight is missing, the dimension has no score and goes to **review**, so a gap never passes silently.

`command` is the escape hatch: anything you can script becomes a signal without changing Forge. Commands run in the pinned container, and their output is recorded so a re-score reads it instead of re-running.

---

## 4. Adding a new collector

When a signal comes up again and again, turn it into a real collector instead of a script:

```python
# forge/collectors/my_collector.py
from forge.collectors import Collector, Context, Result


class MyCollector(Collector):
    id = "my_collector"
    version = "1"  # bump when the output can change

    def collect(self, ctx: Context, params: dict) -> Result:
        # ctx gives the canonical diff, base/head trees, profile,
        # history snapshot and recorded CI results. No network access.
        ...
        return Result(value=0.92)  # or Result(findings=[...])
```

Collector rules:

- Same inputs, same output: no clocks, no network, no randomness, no LLM.
- Every collector has a version, and that version is part of the verdict fingerprint.
- Each collector gets a fixture test with a known diff and its expected value.

---

## 5. Example: ISO 26262 evidence

This dimension applies only to code the profile marks as safety-critical. Copy it from [`dimensions/examples/iso26262.yaml`](../dimensions/examples/iso26262.yaml).

| Signal | Collector | Good | Bad | Weight |
|---|---|---|---|---|
| Changed critical units traced to a requirement ID | `requirement_ids` | 100% | 0% | 0.35 |
| Changed critical units covered by tests that cite a requirement | `coverage` + `requirement_ids` | 100% | 0% | 0.25 |
| MISRA C++ findings added (rule pack) | `rule_pack` | 0 | 5 | 0.20 |
| Safety analysis updated when ASIL-D code changes | `file_present` | yes | no | 0.10 |
| Independent reviewer approved (not the author's team) | `reviewers` | yes | no | 0.10 |

Gates: block below 50, review below 80. Across repos, the lowest value wins.

Other regulations follow the same shape:

- **MISRA or AUTOSAR C++14:** a `penalty` dimension built on a `rule_pack`.
- **ASPICE:** requirement and test traceability plus review evidence.
- **GDPR / privacy:** a `rule_pack` for personal-data fields and logging, plus a `file_present` check on the data-protection assessment when those paths change.
- **Export control:** banned dependencies and crypto checks as `rule_pack` findings, plus a `reviewers` check for the compliance owner.

---

## 6. Reviewing and changing dimensions

Dimensions go through the same review loop as the risk profile and standards:

1. `propose_dimension` drafts the YAML from a short description, such as "ISO 26262 traceability for ASIL code". It suggests collectors, anchors and weights, and the dimension starts as `proposed`.
2. You review it. The skill shows how the dimension would have scored the last 20 merged PRs, so you can tune anchors before anything is enforced.
3. Once merged, it becomes `active`, and only PRs scored after that point use it.
4. `.forge/dimensions/` should have a CODEOWNERS entry, so the right owners approve every change.

### MCP tools

| Tool | Purpose |
|---|---|
| `list_dimensions` | Show active dimensions, with their signals, gates and owners |
| `propose_dimension` | Draft a new dimension and backtest it on recent PRs |
| `backtest_dimension` | Score past PRs with a draft dimension, without enforcing it |
