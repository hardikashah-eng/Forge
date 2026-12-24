# Policy packs: MISRA C++:2023 and ISO 26262-6 for the Compliance check

Status: **built** (backlog FRG-23, P2, "Jun: 1.0"; no dependencies). December 21, 2026.

Nothing here changes a locked spec under `spec/scoring/`. Packs are standards rules, and standards already feed the Compliance dimension through `compliance.v2`. Turning a pack on changes no verdict until a reviewer makes its rules active.

User docs: [../policy-packs.md](../policy-packs.md).

## Problem

Forge's pitch to automotive and other safety-critical teams is that the Compliance gate checks their coding standard deterministically. Today a C++ repo gets Forge's small default rule set and has to write every MISRA or ISO 26262 rule itself, in its own `.forge/standards/cpp.yaml`, with its own mapping to clang-tidy checks. That's the slowest part of adopting the gate for the teams that need it most, and every team's mapping differs, so there's no shared evidence of what "checked against MISRA" means.

[dimensions.md](../dimensions.md) and [`dimensions/examples/iso26262.yaml`](../../dimensions/examples/iso26262.yaml) already name a `misra-cpp-2023` rule pack, but nothing defines one.

## The backlog item and the goal it serves

| | |
|---|---|
| Item | FRG-23 "MISRA C++ and ISO 26262 policy packs" (P2, ~3 days, no dependencies) |
| Why now | Every P0/P1 Forge item is on `main`, in an open PR, or depends on unmerged work (FRG-06c to 06i, 11, 12, 15, 16, 18, 21, 24) or the network (FRG-09, FRG-26). FRG-23 stands alone and is Compliance work, which the December 20 proof replay keeps as one of the two gating scores. |
| Goal | Adoption by safety-critical C++ teams (roadmap "Jun: 1.0": three outside repos gated by Forge), and evidence an assessor can read |
| Verification | Packs load as valid standards rules; turning one on changes no active rule; an active pack rule replaces the default it supersedes; mistakes fail loudly; a finding counts once (`tests/test_policy_packs.py`) |
| Validation (later) | A safety engineer maps each pack rule to their licensed copy and agrees with the checks; one outside C++ repo turns a pack on |

## Goals and non-goals

Goals:

- Two shipped packs, `misra-cpp-2023` and `iso26262-cpp`, each rule with `refs` to the clauses it maps to.
- Turned on per repo in the reviewed standards file, with per-pack and per-rule status.
- Safe default: pack rules ship `proposed`, so turning a pack on is a no-op until reviewed.
- No double counting when a pack rule replaces a default or two packs share a check.
- An evidence view: `forge packs` and MCP `list_policy_packs` show what is checked automatically and what is left to a reviewer, and how a repo uses each pack.
- Deterministic: packs come from Forge's own files, hashed into the standards sources.

Non-goals:

- Full MISRA coverage, or a MISRA checker. Most guidelines need a dedicated analyzer. Forge maps what pinned clang-tidy 18 and its own banned-name check can find.
- Shipping MISRA text. MISRA C++:2023 is copyrighted; packs hold guideline numbers and Forge's own wording only.
- Deviation records (ISO 26262 justified deviations, MISRA deviation permits). Out of scope; see follow-ups.
- The `rule_pack` collector for custom dimensions. Packs make it possible; it's a follow-up.
- C (as opposed to C++) packs, AUTOSAR C++14, CERT.
- Any change to scoring weights or gates.

## Design

```mermaid
flowchart LR
  D["standards/cpp.yaml<br/>(Forge defaults)"] --> A
  P["standards/packs/*.yaml<br/>(shipped, hashed)"] --> A["packs.apply<br/>add pack rules,<br/>set status,<br/>disable superseded"]
  R[".forge/standards/cpp.yaml<br/>packs: [...]<br/>rules: [...]"] -->|packs list| A
  A --> M["standards._merge<br/>repo rules win by id"]
  R -->|rules, checks, toolchain| M
  M --> S["Standards"]
  S --> C["compliance: clang-tidy codes,<br/>rulecheck banned_*,<br/>not_enforced (manual)"]
  P --> V["packreport.view<br/>forge packs / list_policy_packs"]
  S --> V
```

**Pack file** (`standards/packs/<name>.yaml`, shipped in the wheel with the defaults under `forge/_standards/packs`): `pack`, `version`, `language`, `title`, `standard`, and `rules` in the standards rule format plus `refs` (clauses) and `supersedes` (default rule ids). Rules carry no `status`; a test enforces that, so a pack can't ship rules already active.

**Turning packs on** (`packs:` in the repo's standards override): a list of names or `{pack, status, rules}` entries. `packs.apply` runs in `standards.load` *before* the repo's own merge, so precedence is defaults < packs (in listed order) < repo rules. Each pack rule gets `pack: <name>` (an extra field on `Rule`) and its status: shipped `proposed`, then the entry's `status`, then the per-rule `rules:` value. An active pack rule disables the default rules it supersedes and marks them `superseded_by`; the repo can re-enable them by id.

**Counting once.** Linter findings already go to the first active rule that names their code (`compliance._classify`). Forge's own banned-name check (`rulecheck.check`) reported one finding per rule; it now skips a hit (path, line, what) an earlier rule reported. Both packs ban `malloc` and `setjmp`, so without this one call would cost twice. The two packs also agree on severity for every clang-tidy check they share (a test checks this), so pack order never changes a verdict.

**Fail closed.** Unknown pack, wrong language, a pack listed twice, an unknown rule id under `rules:`, or a malformed entry raises `PackError` (a `ValueError`), like a malformed standards file today: the standards don't load, `forge score` fails, the gate doesn't pass.

**Evidence view.** `packreport.view(name, repo)` returns each rule's refs, severity, enforcement (`automatic` with the check keys Forge runs for C++, or `manual`) and, for a repo, its effective status and the defaults it switched off. `forge packs [name] [--repo] [--json]` and MCP `list_policy_packs` print it. Manual rules (`check: { manual: ... }`) already surface through `rulecheck.not_enforced` on every PR once active.

New modules, per [CONTRIBUTING.md](../../CONTRIBUTING.md): `src/forge/packs.py`, `src/forge/packreport.py`, `src/forge/commands/packs.py`, `src/forge/mcp_tools/packs.py`, `tests/test_policy_packs.py`, `docs/policy-packs.md`. Shared files touched: `src/forge/standards.py` (four lines in `load`, the module docstring, one import) and `src/forge/rulecheck.py` (the dedupe). Import graph: `standards → packs` (packs imports nothing from Forge), `packreport → packs, rulecheck, standards`; no cycle.

## Alternatives considered

- **Packs as `extends:` targets** (`extends: forge:misra-cpp-2023`). One parent only, so MISRA plus ISO 26262 would need a combined file; and `extends` is informational today. Rejected.
- **Repo copies the pack YAML** into its own standards file. Works today, but every repo drifts from the mapping, fixes don't reach them, and nothing shows which pack a rule came from. Rejected; a repo can still do this.
- **Ship rules `active`.** Faster adoption, but turning a pack on would change verdicts before anyone reviewed the mapping, against Forge's propose-then-review flow for standards. Rejected; `status: active` on the entry is one line.
- **Order-independent rule matching in `compliance._classify`** (strictest severity wins). Cleaner, but changes a shared file another open PR edits and changes behaviour for existing repos. Rejected for now; the same-severity test keeps packs order-independent.
- **Wrap a MISRA analyzer** (cppcheck premium, commercial tools). Not installable here, licensed, and not deterministic across versions without pinning. Possible later as a check key.

## Testing

`tests/test_policy_packs.py` (17 tests): shipped packs validate as rules with refs, ship no status and supersede only real defaults; no pack unless asked; turning a pack on keeps the active rule set unchanged and adds the pack hash to the sources; an active rule supersedes its default, a proposed one doesn't; per-rule status and the repo's own rules win; five kinds of bad settings fail with clear errors; a pack for another language is refused; shared clang-tidy codes agree on severity; one banned import hit counts once across two rules; manual rules are listed as not enforced; the pack view shows coverage and repo status; `forge packs` prints both packs, JSON, and exits 2 for an unknown pack.

Not tested here: clang-tidy and tree-sitter actually finding C++ violations (neither runs in this environment; the C++ runner tests cover the pipeline when they are installed).

## Risks

- **Wrong clause numbers.** The MISRA numbers are from Forge's knowledge of MISRA C++:2023, not checked against a licensed copy. Mitigation: rules ship proposed; the docs, pack header and every `forge packs` table say to verify; ids are descriptive (`misra-cpp-2023.no-goto`), so a wrong number is fixed in `refs` without renaming a rule.
- **Overclaiming.** A team might read "MISRA pack on" as "MISRA compliant". Mitigation: the pack is titled partial, the table states coverage counts, and the doc says most guidelines aren't covered.
- **False positives from `banned_calls`.** `system` and `free` match any call by that name, a member function included. Mitigation: proposed by default; per-repo `paths`/`exclude` or a replacement rule.
- **Behaviour change in `rulecheck`.** A repo that had two active rules banning the same name now pays once, not twice. That matches the documented "no double counting"; it can only lower a score.

## Trade-offs and assumptions

- Defaulted: pack rules ship `proposed`; turning a pack on is a no-op until reviewed. Reversible per repo in one line.
- Defaulted: no pack rule ships at `block`. MISRA "required" and ISO "highly recommended" become `error` (10 points), advisory or justify-able items `warning`. Teams raise to `block` per repo.
- Defaulted: MISRA's `goto` rule (advisory) ships at `error` so it agrees with ISO 26262's unconditional-jumps rule on the same clang-tidy check.
- Defaulted: supersede only Forge's defaults, never another pack's rules; overlaps between packs are handled by count-once.
- Assumed: clang-tidy 18 (the pinned version) has every check the packs name.
- Assumed: ISO 26262-6:2018 table numbering (Table 1 coding topics, Table 6 unit design principles).
- Trade-off: packs are C++ only; Python teams get nothing new here.

## Follow-ups

- Check every `refs` number against licensed copies; record who checked and when in the pack header (`reviewed:`).
- `rule_pack` collector for custom dimensions, so `dimensions/examples/iso26262.yaml` can count new pack findings.
- Deviation records: a reviewed file of justified deviations per rule and path, shown on the scorecard.
- AUTOSAR C++14 and CERT C++ packs; a C pack (MISRA C:2023) once the C runner splits from C++.
- `propose_standards` (FRG-04, PR #54) could offer packs when it detects safety-critical C++; `with_override` from that PR should apply packs too once both merge.
- A one-line mention under Compliance in the README once the roadmap step's paragraph is next edited.
