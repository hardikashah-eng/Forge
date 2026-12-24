# Policy packs: MISRA C++ and ISO 26262

A policy pack is a set of standards rules that Forge ships for a coding or safety standard. A C++ repo turns a pack on in its own standards file, and the pack's rules then run in the **Compliance** check like any other rule: linter checks through clang-tidy, banned headers and calls through Forge's own checker, and anything Forge can't check listed on every PR for a reviewer.

| Pack | Standard | Rules | Checked automatically | Listed for a reviewer |
|---|---|---|---|---|
| `misra-cpp-2023` | MISRA C++:2023 (a small, partial mapping) | 15 | 14 | 1 |
| `iso26262-cpp` | ISO 26262-6:2018, Table 1 (coding guideline topics) and Table 6 (unit design principles) | 12 | 9 | 3 |

`forge packs` lists them; `forge packs <name>` shows each rule, the clauses it maps to, its severity and how it is checked. The MCP tool `list_policy_packs` returns the same.

## Turning a pack on

In `.forge/standards/cpp.yaml`, through review like any standards change:

```yaml
language: cpp
packs:
  - misra-cpp-2023                       # rules added as shipped: proposed
  - pack: iso26262-cpp
    status: active                       # every rule of the pack active...
    rules:                               # ...except where a rule says otherwise
      iso26262.no-global-variables: disabled
```

- **Every pack rule ships as `proposed`.** Turning a pack on adds its rules to the list (`forge packs <name> --repo .` shows them) but changes no verdict. A reviewer makes rules active, all at once with `status: active` or one by one under `rules:`, as with [proposed standards](compliance.md#5-reviewing-adding-and-changing-rules).
- **The repo's own rules still win.** A rule under the file's own `rules:` with a pack rule's `id` replaces it entirely, as it replaces a default rule. Use that to raise a severity or narrow `paths`.
- **Superseded defaults.** When a pack rule is *active*, the Forge default rules it replaces (`supersedes`) are switched off, so a finding isn't penalized twice. For example, `misra-cpp-2023.no-c-style-casts` replaces `cpp.no-c-style-casts`. A proposed pack rule never switches a default off. A repo can turn a superseded default back on under its own `rules:`.
- **A finding counts once.** If two active rules ban the same call (both packs ban `malloc`), the hit is reported under the first rule only: defaults first, then packs in the order listed, then the repo's own rules. The packs agree on severity wherever they share a clang-tidy check, so the order never changes a verdict.
- **Mistakes fail loudly.** An unknown pack, a pack for another language, a pack listed twice or a `rules:` entry for a rule the pack doesn't have stops the standards from loading, the same as a malformed standards file today: `forge score` exits with the error and the gate doesn't pass. A typo fails closed; it can't silently switch a pack off. Standards, packs list included, are read from the tip of the target branch, so a PR can't turn a pack off for itself.

Packs are read from Forge's own files, never from the repo being scored, so a PR can't change what a pack holds. Each pack's sha256 is listed in the standards sources (`forge-pack:<name>`), which are part of the verdict fingerprint, as are the repo's standards file and the defaults.

## What the packs are, and aren't

- **Partial.** `misra-cpp-2023` covers 15 of the standard's guidelines; most are not covered at all. A rule mapped to a clang-tidy check is only as strict as that check (for example, `cppcoreguidelines-pro-type-cstyle-cast` finds C-style casts but not functional-notation casts).
- **Forge's mapping.** `refs` give guideline numbers and table items, never the standard's text: MISRA C++:2023 is copyrighted, and every title and description is Forge's own wording. Check the numbers against your licensed copy before citing a pack as compliance evidence.
- **No deviation records.** ISO 26262 allows justified deviations per ASIL. A pack checks code; the justification lives in your safety case. Turn a rule off, or narrow its `paths`, in a reviewed standards change that says why.
- **Manual rules are listed, not skipped.** Rules with `check: { manual: ... }` (single entry and exit, no undefined behaviour, concurrency) have no static check. When active, they appear on every PR under "rules not enforced (review by hand)".
- **Severities.** Packs use the standards severities (`error` costs 10 points, `warning` 3). None ships at `block`; raise a rule to `block` per repo if a finding must stop a merge.

## Rules

`forge packs misra-cpp-2023` and `forge packs iso26262-cpp` print the full tables. In short:

- **misra-cpp-2023:** no dynamic memory, no C-style casts, no casting away const, no `reinterpret_cast`, no recursion, `nullptr` only, braces around bodies, no `goto`, explicit single-argument constructors, no `setjmp`/`longjmp`, no `<csignal>`, no `atoi` and friends, no `system()`, no C stdio, and (by a reviewer) no undefined behaviour.
- **iso26262-cpp:** low complexity, single entry and exit (reviewer), no dynamic objects, initialised variables, no name reuse (reviewer; build with `-Wshadow`), avoid globals, restricted pointers, no implicit narrowing conversions, no hidden control flow, no unconditional jumps, no recursion, and concurrency reviewed (reviewer).

The design record is [design/2026-12-21-policy-packs.md](design/2026-12-21-policy-packs.md).
