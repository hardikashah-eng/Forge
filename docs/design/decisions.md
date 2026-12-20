# Decision records: what was chosen, why, and what backs it

Status: **design, not built**. December 19, 2026. Not yet placed on the roadmap; where it goes is the owner's call (see [Build order](#build-order)).

Nothing here changes a locked spec. The confidence rule below is a draft; its proposed home is a new locked spec, `spec/scoring/decisions.v1.md`, adopted in its own reviewed PR.

## The short version

Agents make design choices inside PRs (a data structure, a dependency, a language, a service boundary) and the reasoning disappears with the session. Forge's dimensions measure the shape of the code; they can't say whether the choice fits the problem.

A **decision record** makes the choice explicit and checkable:

1. **Everything considered is written down.** The options, each one's pros and cons, the assumptions the choice rests on and its known limitations are required fields. A record without them fails the schema check.
2. **Reasons are claims, and claims need evidence.** A benchmark Forge runs itself, or independent sources (papers, standards, official documentation, case studies) whose quoted passages Forge checks against a stored copy.
3. **Confidence comes from a locked rule over checked facts**, never from the author's or a model's own stated confidence.
4. **An approved record becomes ground truth**, like the reviewed risk profile. Later PRs are checked against it, its assumptions are watched, and its limitations are shown to whoever touches the same code.

The agent may write the reasoning. The confidence comes from checks the agent can't influence.

## The record

One YAML file per decision in `.forge/decisions/`, linked from the PR with a `Forge-Decision: DR-0042` trailer. The same format covers architecture, design and code-level choices, and works for non-coding tasks with no PR (`forge decision check <file>`).

```yaml
id: DR-0042
title: Ring buffer for the ingest queue
level: code                  # architecture | design | code
status: proposed             # proposed | accepted | superseded
scope: ["src/ingest/queue.py"]
context: "Bounded FIFO, at most 4k items, dequeue on the hot path"

options:                     # at least two
  - name: ring buffer on array
    chosen: true
    pros:
      - text: "O(1) dequeue, contiguous memory"
        claim: C1
    cons:
      - text: "Fixed capacity; a resize copies every item"
        accepted_because: "Size is bounded at 4k (A1)"
  - name: linked list
    chosen: false
    pros:
      - text: "Grows without copying"
    cons:
      - text: "One allocation and one pointer hop per item"
        claim: C1
    rejected_because: "Growth isn't needed (A1); slower at this size (C1)"

claims:
  - id: C1
    text: "At 4k items the ring buffer dequeues faster than a linked list"
    evidence:
      - type: benchmark      # run by Forge in the sandbox
        path: bench/queue_bench.py
        expect: "ring_ns < list_ns"
      - type: source         # paper, standard clause, official docs, case study
        tier: primary        # primary | case_study | vendor
        ref: "doi:10.0000/example"
        publisher: "example-publisher"
        quote: "<a short passage that supports the claim>"

assumptions:
  - id: A1
    text: "The queue never holds more than 4k items"
    check:
      type: test             # test | assertion | metric | unverified
      ref: "tests/test_queue.py::test_capacity_is_enforced"
    if_false: "Revisit DR-0042"

limitations:
  - text: "Single producer only"
    impact: "Not safe for the planned multi-writer ingest"
    tracked_in: "#311"

supersedes: null
reviewed_by: null            # set by the approving review, never by the author
```

### Two forms

Requiring the full form for every small choice would produce boilerplate, and boilerplate gets filled in carelessly.

| Level | Required |
|---|---|
| `architecture`, `design` | Full form: ≥ 2 options with pros and cons, claims with evidence, ≥ 1 assumption, ≥ 1 limitation |
| `code` | Short form: the choice, one alternative with `rejected_because`, one accepted con, one assumption. Claims and limitations optional. |

## What Forge checks, with no LLM

**Completeness (schema).**

- At least two options; exactly one `chosen: true`.
- Every option has at least one pro and one con. A chosen option with no cons, or a rejected option with no pros, fails: both are signs of a one-sided record.
- Every con of the chosen option has `accepted_because`. Every rejected option has `rejected_because`.
- At least one assumption and one limitation, or an explicit `none: "<reason>"` that the reviewer sees.
- Every reference resolves: claim and assumption ids exist, `scope` paths exist at the head, `tracked_in` names a real issue.
- A pro or con that links a `claim` inherits that claim's confidence. One that doesn't is shown as **opinion**.

**Evidence.**

| Evidence | Check | Where it runs |
|---|---|---|
| `benchmark` | Forge runs it and evaluates `expect` | The sandboxed test job (`forge tests run`), because it executes PR code. Never in the score job. |
| `source` | The reference resolves; the quoted passage appears in the retrieved text; the content hash and retrieval date are stored | A separate trusted **evidence job** with network access. It writes a snapshot record; the score job reads the snapshot and stays offline. |
| Independence | Distinct `publisher` values, not counting `tier: vendor` and not counting the author or the authoring agent | Score job |

The quote check is the important one. Fabricated or misattributed citations are the main failure of machine-written reasoning, and an exact-match check against the stored text catches them without a model.

A source the evidence job can't retrieve (paywall, dead link) is reported as **unverified**, not as a failure. A person can supply the passage; Forge then stores its hash and marks who supplied it.

Forge stores hashes and short quotes, never copies of the sources.

## Confidence (draft rule)

Per claim, the highest level whose condition holds:

| Level | Condition |
|---|---|
| **Reproduced** | A `benchmark` ran in the sandbox and its `expect` held |
| **Corroborated** | ≥ 2 verified sources from different publishers, tier `primary` or `case_study` |
| **Supported** | 1 verified source, tier `primary` or `case_study` |
| **Unsupported** | Anything else, including vendor-only sources and unverified quotes |

Per decision:

1. Start from the **lowest** level among the claims the chosen option's pros and the `rejected_because` reasons rely on.
2. Drop one level if any assumption's check is `unverified`.
3. Cap at **Supported** while a reviewer-recorded counter-source is unresolved.

Levels, not a 0–100 number: there is nothing here to calibrate a number against yet. If the outcome ledger later shows that low-confidence decisions are reverted or rewritten more often, that is the evidence for a scored dimension.

## Assumptions are tripwires

An assumption with a check is watched on every later PR:

| `check.type` | Forge does |
|---|---|
| `test` | The named test must exist in the target branch's tests and pass in the trusted test evidence |
| `assertion` | The named function must still contain the assertion |
| `metric` | Recorded only; counts as unverified until an adapter reads it |
| `unverified` | Listed on the scorecard; lowers confidence |

When a watched check fails or disappears, Forge flags **every decision that depends on that assumption** and sends the PR to review. A PR that deletes the test behind an assumption is already caught by test integrity; this adds which decisions it undermines.

## Limitations carry forward

A PR that touches a path in an accepted record's `scope` gets that record's limitations on its scorecard. An agent extending the queue sees "single producer only" before it builds a second writer on top of it. `find_decisions` gives agents the same answer before they start.

## In the gate

**Triggers.** A record is required when the PR, measured deterministically:

- adds a dependency to a manifest;
- adds the first file of a language the repo didn't have;
- adds a new top-level package or module;
- changes a public interface that has callers (already found by Breaks);
- adds a module under a path whose profile criticality is at or above a policy threshold.

```yaml
# .forge/policy.yaml
decisions:
  required_on: [new_dependency, new_language, new_module, public_interface, critical_path]
  critical_path_min: 0.8
  on_missing: review          # never a silent pass
  on_incomplete: review
  min_confidence: supported   # below this, the decision is listed for the reviewer
```

**Trust.**

- A record added by a PR is judged in that PR as *data*; nothing in it is executed outside the sandbox.
- `status: accepted` and `reviewed_by` are set by the approving review of `.forge/decisions/` (a CODEOWNERS path), never by the author.
- Accepted records are read from the **target branch**. A PR that edits one goes to review; changing a decision means a new record with `supersedes:`.
- A decision can send a PR to review. It never approves one.

**Scorecard.** One row, shown and gated on completeness only:

```text
Decisions  DR-0042 ring buffer for the ingest queue · confidence: Reproduced
           accepted cons: 1 · assumptions: 1 (0 unverified) · limitations: 1
```

**Evidence pack.** For regulated code the record fills the missing link: requirement → decision → evidence → diff → tests → approver.

## What an LLM judge may add (advisory only)

Schema checks prove the fields are filled in, not that they're honest. An LLM judge is useful for what no deterministic check can see:

- an obvious option that's missing, or a rejected option described as a strawman;
- a con of the chosen option that was left out;
- whether a verified passage actually supports the claim, and applies to this context;
- a search for counter-evidence, by a second judge whose only task is to find it.

These appear in the advisory section of the scorecard. They're never scored and never in the fingerprint, as with other advisory findings ([evidence.md](../evidence.md)). The judge reads untrusted PR text, so it can add a reviewer but can't remove one.

## MCP tools and commands

| Tool | Command | Purpose |
|---|---|---|
| `record_decision` | `forge decision new` | Draft a record from a short description; the skill calls it when a trigger fires |
| `verify_decision` | `forge decision check` | Schema, references, evidence status and confidence for one record |
| `find_decisions` | `forge decision find <path>` | Accepted decisions, assumptions and limitations that cover a path |

## Gaming and limits

- **A verified quote proves the source says it, not that it's true.** Human review of the record stays mandatory; the tiers and the independence count only make weak support visible.
- **Cherry-picking.** A record can cite only the sources that agree. The counter-evidence judge and the reviewer-recorded counter-source are the answer, and neither is a proof.
- **Filler pros and cons.** The schema can require a con; it can't require a real one. Claims linked to evidence are separated from opinion on the scorecard for that reason.
- **Benchmarks written to win.** A benchmark is PR code. It runs in the sandbox and its `expect` is checked, but whether it measures the right workload is a reviewer's judgment.
- **Publisher is declared.** Independence counting trusts the `publisher` field until the evidence job derives it from the resolved reference.
- **Cost.** No tokens in the required path. The evidence job fetches each source once per record version.

## Build order

1. Schema, completeness checks and `forge decision check` (deterministic, no network).
2. Triggers and the policy block; scorecard row; `find_decisions`.
3. Assumption tripwires on trusted test evidence.
4. Evidence job: snapshots, quote check, independence; the confidence rule as `spec/scoring/decisions.v1.md`.
5. Advisory judges.

Steps 1–3 need nothing that isn't already in Forge. The roadmap currently puts proof (outcomes, backtest, shadow mode) first; this design doesn't argue for moving ahead of it.

## Prior art

- Michael Nygard, "Documenting Architecture Decisions" (2011): the architecture decision record, with context, decision and consequences.
- MADR (Markdown Architectural Decision Records): adds considered options with the pros and cons of each.
- Zdun, Capilla, Tran and Zimmermann, "Sustainable Architectural Design Decisions" (IEEE Software, 2013): the Y-statement, which names the accepted downside alongside the choice.

What this design adds to them: required fields that are machine-checked, claims tied to evidence Forge verifies, a confidence rule that doesn't depend on the author, and assumptions that are watched after the decision is made.
