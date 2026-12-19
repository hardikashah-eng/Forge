# Compliance: build, type, lint, test and language standards

Compliance is the ninth scorecard dimension. It turns every check failure in a PR into negative points, scored separately for each language the PR touches.

Each language gets a **standards file**: plain YAML that lists the checks and best-practice rules for that language, each with its reason. Forge ships defaults in [`standards/`](../standards). A repo copies and edits them under `.forge/standards/`, and changes go through review like any other code. For example, a C++ repo can add "no threads" or cap the language at C++14.

---

## 1. What counts as a failure

Only failures **the PR introduces** are penalized. Forge runs the same checks at the base and head commits and compares the findings. A finding is matched across the two runs by rule, file and a normalized snippet, so moved code doesn't look new.

Failures that already exist at the base commit are listed in the report but cost nothing. The PR shouldn't pay for legacy debt it didn't add.

| New finding | Penalty | Gate |
|---|---|---|
| Build or compile failure | 100 | **Block** |
| Test that passed at base and now fails | 25 each | **Block** |
| Flaky test (fails, then passes on retry) | 5 each | Review |
| Type-check error | 10 each | Review |
| Standards rule, severity `block` | 40 each | **Block** |
| Standards rule, severity `error` | 10 each | — |
| Lint error | 5 each | — |
| Standards rule, severity `warning` | 3 each | — |
| Lint warning | 1 each | — |
| Formatting violation | 1 per file | — |
| Test removed, or newly skipped | 20 each | Review |
| Test assertions reduced | 10 each | Review |
| Assertion that can never fail added (`assert True`, `expect(true).toBe(true)`, `assert!(true)`, `EXPECT_EQ(1, 1)`) | 10 each | Review |
| New test that asserts nothing | 10 each | Review |
| Tests switched off: CI test command removed or ignoring failure, test filters, runner exclusions, Go build tags on tests, lower coverage threshold | 40 each | **Block** unless declared with a `Forge-Test-Change:` trailer, then review (`on_test_bypass`) |
| A check that would run the PR's code (Rust) without `--allow-exec` | — | Incomplete evidence: **review** (`on_sandbox_required`) |
| A required check couldn't run | — | Incomplete evidence: **block** (`on_check_error`) |
| A tool ran at a version other than the pin | — | Incomplete evidence: **block** (`on_toolchain_mismatch`) |
| Changed code in a language Forge can't score yet | — | Incomplete evidence: **review** (`on_unscored_language`) |
| A dependency the type checker can't see | 0 | Incomplete evidence: listed, pass (`on_dependency_gap`) |

Penalties can be changed per repo in the standards file.

### No double counting

Every finding counts in exactly one dimension:

- Lint rules tagged `category: readability` (naming, function length) count only in **Readability**.
- Deleted, skipped or weakened tests count here (test integrity) until the **Breaks** dimension ships; then they move there.
- Everything else (build, type, test results, lint, formatting, standards rules) counts here.

### Languages

| Language | Type check | Lint | Format | Test integrity understands |
|---|---|---|---|---|
| Python | mypy `--strict` | ruff | ruff format | pytest, unittest (`assert`, `self.assert*`, `pytest.raises`; `skip`/`xfail`) |
| Go | `go build` | `go vet` | gofmt | `func TestX(t *testing.T)` (`t.Error*`/`t.Fatal*`, testify; `t.Skip`) |
| Rust | rustc via clippy (`--allow-exec`) | clippy (rules switch on restriction lints) | rustfmt | `#[test]` anywhere, including inline `mod tests` (`assert*!`; `#[ignore]`) |
| TypeScript | tsc | ESLint `recommendedTypeChecked` + rules | Prettier | Jest/Vitest/Mocha `it`/`test` (`expect`, `assert`; `.skip`, `.todo`, `xit`) |
| C / C++ | `clang++ -fsyntax-only` | clang-tidy | clang-format | GoogleTest, Catch2 (`EXPECT_*`/`ASSERT_*`, `REQUIRE`/`CHECK`; `DISABLED_`, `GTEST_SKIP`) |

A compile error in Go, Rust or C++ means the code no longer builds, so it costs the build-failure penalty. Nothing from the PR is run unless `--allow-exec` is given: Go builds with `CGO_ENABLED=0` and `-o /dev/null`, TypeScript tools are installed by Forge outside the repo with `--ignore-scripts` and never load the repo's JavaScript configs, and C++ is only parsed. Rust's clippy has to compile the crate, which runs build scripts and procedural macros, so it runs only in a sandbox job with `--allow-exec`.

### Test bypass

Tests can be made to "pass" without touching a test, by stopping them from running. Forge compares CI files (GitHub Actions, GitLab CI, Bitbucket Pipelines, Azure Pipelines, CircleCI, Jenkins, Makefiles and others), test-runner config and coverage settings at base and head, and flags each such change (40 points, block by default). If the change is intended (say, a suite moved to another repo), declare it in a commit trailer:

```text
Forge-Test-Change: the Go suite moved to platform-go
```

It's still scored and goes to human review, but it isn't blocked.

The same applies to **gate tampering**: changing or deleting Forge's gate workflows, or adding a workflow that can write commit statuses or checks, or that names the gate's status. Such a workflow could report the gate as passed, so it is blocked unless declared, and then goes to review.

---

## 2. Calculating the score

Penalties are added up per language, using the findings in that language's files:

```text
Compliance_lang = max( 0, 100 − defects − min(hygiene, 15) − min(cosmetic, 5) )
Compliance      = min over all languages the PR touches
```

Every finding has a **tier**, set per language in the standards file (`tiers:`, where the longest matching code prefix wins). Defects (type errors, likely bugs, security issues, `error` and `block` rules, test integrity) cost full points. Hygiene findings (unused names, noisy heuristics, `warning` rules) and cosmetic ones (formatting, line length, import order) are capped, so style noise can't drown out a real defect. Two more limits:

- After the third finding of the same code, each more costs 1 point.
- Test-integrity points are capped at 40, but any one of them still sends the PR to review.

All caps and gates live in `.forge/policy.yaml`. See [trust-model.md](trust-model.md) for the reasoning and the [baseline](baseline/README.md) for how they were calibrated.

The lowest language wins. A clean Python change doesn't hide a failing C++ build in the same PR.

Default gates:

- **Block:** any build failure, new test failure or `block` rule, a check that can't run, or a tool at the wrong version.
- **Review:** compliance below 80, test integrity findings, or changed code Forge can't score.

Example: a PR touches C++ and Python. The C++ side adds one type error (10), two lint warnings (2) and one `warning` rule hit (3), giving 100 − 15 = 85. The Python side is clean, giving 100. Compliance is 85.

---

## 3. Keeping it deterministic

- **Pinned toolchains.** Tool versions (compiler, linters, type checkers, test runners) are set in each standards file and run in one pinned container image. Its digest is part of the verdict fingerprint.
- **Recorded test results.** The gate's test job runs the tests once (`forge tests run`), with the target branch's tests and runner config, as an unprivileged sandbox user. The scorer reads the recorded evidence (`--test-evidence`), and re-scoring a PR re-reads it instead of re-running the tests, so flakiness can't change a score after the fact. Runners: pytest, `go test -json`, `cargo test`, Jest, Vitest and CTest. Setup and test commands can be set per repo under `tests:` in the standards file (`tool`, `setup`, `run`, `trusted`). See [trust-model.md](trust-model.md#trusted-test-evidence).
- **Fixed retry policy.** A failing test is retried once. Fail-then-pass is marked flaky; failing twice is a failure.
- **Matching local and CI runs.** Agents running a pre-flight check locally use the same container image as CI, so they see the same findings CI will.

---

## 4. Standards files

Each language has one file. A repo's own file `extends` the Forge default and changes only what it needs. Only repo files that differ from the default need to be committed.

```text
standards/                  # shipped with Forge (defaults)
  cpp.yaml  python.yaml  go.yaml  typescript.yaml  rust.yaml
.forge/standards/           # in the repo being scored (overrides)
  cpp.yaml
```

### Format

```yaml
language: cpp
extends: forge:cpp@0.1.0          # pinned default to inherit from
files: ["**/*.cc", "**/*.cpp", "**/*.h", "**/*.hpp"]

toolchain:                        # pinned; part of the fingerprint
  compiler: clang-17
  std: c++17                      # highest language standard allowed

checks:                           # each one maps to a row in the penalty table
  build:     { cmd: "cmake --build build", required: true }
  typecheck: { tool: clang, flags: ["-Wall", "-Wextra", "-Werror"] }
  lint:      { tool: clang-tidy, config: .clang-tidy }
  format:    { tool: clang-format }
  tests:     { cmd: "ctest --output-on-failure", required: true }

penalties:                        # optional per-repo override of section 1
  lint_warning: 1

rules:
  - id: cpp.no-raw-new-delete
    title: No raw new/delete
    description: Own memory with std::unique_ptr, std::make_unique or containers.
    rationale: Raw ownership causes leaks and double frees.
    severity: error               # block | error | warning | info
    check: { clang_tidy: [cppcoreguidelines-owning-memory] }
    paths: ["src/**"]
    status: active                # active | proposed | disabled
    owner: hardik
    reviewed: 2026-12-17
```

Every rule needs `id`, `title`, `description`, `rationale`, `severity`, `check` and `status`. The `rationale` is what reviewers judge the rule by.

### Ways a rule can be checked

| `check` key | What it does |
|---|---|
| `clang_tidy`, `ruff`, `eslint`, `clippy`, `staticcheck`, … | Maps the rule to rule names in a pinned linter |
| `compiler_flags` | Fails the build if the flags aren't met (for example `-std=c++14`) |
| `banned_includes` / `banned_imports` | Forbids headers, modules or packages |
| `banned_symbols` | Forbids functions, types or macros by fully qualified name |
| `banned_calls` | Forbids calls by name (`panic`, `malloc`, `eval`) |
| `ast_grep` | A structural code pattern ([ast-grep](https://ast-grep.github.io/)) for anything else (planned) |
| `cmd` | A custom command; a non-zero exit is one finding (runs only in the test sandbox) |

All of these are deterministic. None of them uses an LLM. `banned_*` rules are checked by Forge itself in every language. A rule whose check Forge can't run yet is listed on the PR as **not enforced**, so a reviewer checks it by hand; it is never silently skipped.

---

## 5. Reviewing, adding and changing rules

Standards are reviewed like the risk profile:

1. **Propose.** `scan_repo` detects the languages in the repo. `propose_standards` then drafts `.forge/standards/<lang>.yaml` from the defaults and your existing linter configs (`.clang-tidy`, `pyproject.toml`, `.eslintrc`, and so on). Every rule starts as `proposed`.
2. **Review.** The skill walks you through the proposed rules. You keep, change or drop each one, and only reviewed rules become `active`.
3. **Change later.** `propose_standard_change` edits a rule and opens a PR. `.forge/standards/` should have a CODEOWNERS entry, so only its owners can approve changes to it.
4. **Publish.** `render_standards` turns the YAML into `STANDARDS.md`, a readable page listing each rule with its rationale and owner, so people can review the standards without reading YAML.

A rule change takes effect when its PR merges, and only for PRs scored after that. Standards are always read from the **tip of the target branch**, never from the PR being judged, so a PR can't relax its own rules. The standards commit is part of the fingerprint, so you can always see which rules a past verdict used.

### Example: C++ with no threads, capped at C++14

```yaml
# .forge/standards/cpp.yaml
language: cpp
extends: forge:cpp@0.1.0

toolchain:
  std: c++14                      # override: no C++17 or newer features

checks:
  typecheck: { tool: clang, flags: ["-std=c++14", "-Wall", "-Wextra", "-Werror"] }

rules:
  - id: cpp.max-standard
    title: C++14 only
    description: No C++17 or newer features (std::optional, if constexpr, structured bindings, …).
    rationale: The target toolchain and the safety-certified compiler support C++14 only.
    severity: block
    check: { compiler_flags: ["-std=c++14", "-pedantic-errors"] }
    status: active
    owner: hardik
    reviewed: 2026-12-17

  - id: cpp.no-threads
    title: No raw threads
    description: Don't create threads directly; use the platform task scheduler.
    rationale: Scheduling must be deterministic and analyzable on the target ECU.
    severity: block
    check:
      banned_includes: ["<thread>", "<future>", "<pthread.h>"]
      banned_symbols: ["std::thread", "std::jthread", "std::async", "pthread_create"]
    paths: ["src/**"]
    exclude: ["src/platform/scheduler/**"]   # the one place allowed to make threads
    status: active
    owner: hardik
    reviewed: 2026-12-17
```

---

## 6. MCP tools

| Tool | Purpose |
|---|---|
| `check_compliance` | Run the pinned checks at base and head, and return the new findings, penalties, test bypasses and incomplete evidence per language |
| `check_tests` | Fast, tool-free test integrity and test-bypass check for every language |
| `list_languages` | Languages, checks and pinned tools, and which checks need `allow_exec` |
| `list_standards` | Show the rules for one or every language, with rationale, owner and which ones Forge enforces |
| `propose_standards` | Draft standards files for the languages detected in the repo |
| `propose_standard_change` | Add, change or disable a rule, and open a PR for review |
| `render_standards` | Generate `STANDARDS.md` from the YAML |
