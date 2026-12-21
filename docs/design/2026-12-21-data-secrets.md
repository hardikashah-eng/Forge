# Secrets in data files

Status: **built**. December 21, 2026. Roadmap step 5 (evidence) and the Security dimension's blind spots; no backlog id.

Nothing here changes a locked spec or a gate. The result is shown on the scorecard, never scored, never gated and never in the scorecard's fingerprint.

User docs: [../data-secrets.md](../data-secrets.md).

## Problem

Security scores only SARIF findings that CI hands to the gate ([security.v1](../../spec/scoring/security.v1.md)). For secrets, that means whatever gitleaks or another scanner reports. Those scanners are weakest exactly where agent PRs tend to leak:

- **Notebook outputs.** An agent runs a notebook to check it and commits the result. A cell that printed `os.environ` or a key file is stored as JSON strings with escaped newlines; multi-line rules (private keys) don't match, and many repos exclude `*.ipynb`.
- **Env templates.** `.env.example` filled in from a real `.env`.
- **Fixtures and captures.** Recorded HTTP traffic (`.har`, VCR cassettes) with `Authorization` headers; YAML/JSON fixtures copied from a real config. `tests/fixtures/` is a common scanner exclusion.

Generic scanners also redact these poorly: their findings print the matched line, which in a notebook is often the whole secret.

## Goal

Show a reviewer, on the scorecard, every secret-looking value a PR **adds** in a data file, with its place and kind, without printing the value. High precision first: a section that cries wolf gets ignored.

## Goals and non-goals

Goals:

- Decode each format the way it stores data: JSON (`.json`, `.ipynb`, `.har`), YAML (all documents), TOML; line-based for env, ini and properties files, and as a fallback when a file doesn't parse.
- Known token formats with issuer-specific shapes, plus random values under secret-named keys.
- Skip obvious placeholders and keys that only name a secret's URL, id, hash or length.
- Count only values the PR adds, across its files (a moved fixture isn't new).
- Never print a value; at most the issuer's public prefix and the length.
- Standard library plus what Forge already depends on (PyYAML, pydantic). No new dependency.
- New modules only: `forge/data_secrets.py`, `forge/commands/data_secrets.py`, `forge/mcp_tools/data_secrets.py`, `tests/test_data_secrets.py`.

Non-goals:

- Gating or scoring. The December 20 proof replay keeps only Compliance and Security gating, and this is a heuristic, not a scanner's SARIF.
- Source code. gitleaks already covers it in this repo's `security.yml`.
- Verifying a token against its issuer (network calls from the gate).
- History scanning. Only the PR's diff between base and head.
- An allowlist file. A file in the PR's tree would let the PR silence itself; placeholders are the escape hatch.

## Design

1. **Files.** Changed and deleted paths between the merge base and head (`gitutil`), kept when `file_kind` names them: `notebook`, `env`, `capture`, `fixture` (under `tests/`, `fixtures/`, `examples/`, `cassettes/`… or named `*example*`, `*sample*`, `*mock*`) or `data`. Lock files are skipped; binary files and files over `MAX_BYTES` are listed as not read.
2. **Decode.** JSON, YAML or TOML into data; on a parse error, read as text. A notebook's lists of strings that each end in a newline are joined back into one string, so a key split across lines reads whole. Values under binary MIME types (`image/png`) are skipped.
3. **Find.** Every decoded string goes through the token rules; then, if none matched and its key is secret-named, through the random-value test. Text files use the same rules per line, and `KEY=value` / `key: value` assignments for the random-value test.
4. **Locate.** A hit carries the file line (searched in the raw text, escaped or not), and the place: `cell 4, output 1` for notebooks, a key path elsewhere.
5. **Compare.** Each hit's identity is `(rule, SHA-256 of the value)`. Base and head are scanned the same way; a head hit is *added* only while the head holds more of that identity than the base. The rest are *moved*; base surplus is *removed*.
6. **Report.** A pydantic `Report` (schema `forge.data-secrets/v0`) with a SHA-256 fingerprint of its contents. `forge score` appends its Markdown through the `score_extras` hook after scoring; `--no-data-secrets` leaves it out.

```mermaid
flowchart LR
  diff["git diff base..head\n(changed + deleted paths)"] --> kind{"file_kind?"}
  kind -- "no (code, lock, docs)" --> skip[ignored]
  kind -- "notebook / env / fixture / capture / data" --> read["read base + head blobs\n(size, binary checks)"]
  read --> decode{"parses as\nJSON / YAML / TOML?"}
  decode -- yes --> walk["walk strings\n(join notebook lines,\nname/value pairs)"]
  decode -- no --> lines["line by line\n+ KEY=value"]
  walk --> rules["token rules\n+ secret-named random values\n− placeholders"]
  lines --> rules
  rules --> cmp["compare by (rule, sha256)\nhead surplus = added"]
  cmp --> card["scorecard section\n(informational)"]
  cmp --> cli["forge data-secrets\n--json / --fail-on"]
  cmp --> mcp["MCP data_secret_report"]
```

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Add rules or notebook handling to the Security dimension | Changes a locked, gating spec; the replay doesn't support new gating inputs |
| Run gitleaks or detect-secrets on decoded copies of the files | A new tool to pin and download in the gate; gitleaks already runs on raw files in `security.yml` |
| Emit SARIF so Security scores it | Would make a heuristic gate. Kept as a follow-up once precision is measured |
| Entropy alone, any key | Floods on hashes, ids and base64 test data; the key-name condition is what keeps precision |
| An allowlist file (`.forge/data-secrets-allow.yaml`) | Read from the PR's tree it lets a PR hide its own hits; read from the target branch it can't cover the PR's new fixtures. Placeholders cover the legitimate cases |

## Testing

`tests/test_data_secrets.py` (52 tests): file kinds; each rule found; placeholders and non-secret keys skipped (AWS `EXAMPLE` keys, `${VAR}`, `ENC[…]`, UUIDs, `TOKEN_URL`, bcrypt hashes, local hosts, short passwords, prose); notebook outputs located by cell and output with escaped multi-line private keys; HAR headers; broken JSON/YAML falling back to text; values never in the JSON or Markdown; moved and removed values not counted; size and binary limits; Markdown cap; stable fingerprint; CLI exit codes; the scorecard section leaves the fingerprint unchanged; the MCP tool. Test tokens are built at run time from pieces and a hash, so the test file itself holds nothing gitleaks matches.

## Risks

- **False negatives** by design: a real secret under a neutral key (`value: …`) with no issuer format, a password shorter than 16 characters, or a value containing a placeholder word (`test`, `demo`, `1234`) is missed.
- **False positives:** a random-looking non-secret under a secret-named key (a public key id named `api_key`). Shown, not gated, so the cost is a reviewer's glance.
- **Showing a hit points at the secret.** The section names file and line but never the value; the PR's diff already holds it.
- **Cost:** two blob reads and a parse per changed data file; files over 5 MB are skipped.

## Trade-offs and assumptions

- **Defaults chosen (safer, reversible):** shown on the scorecard by default, opt-out with `--no-data-secrets`; `--fail-on none` by default; no allowlist; Stripe *live* keys only (test keys are meant to be shared); values never printed.
- **Precision over recall.** The random-value test needs a secret-named key, 16+ characters, letters and digits and ≥ 3 bits/char.
- **Assumes** data files are UTF-8 (others are decoded with replacement), and that the issuer formats in `RULES` are stable as documented by each issuer.
- **Line numbers are best effort** for decoded values: the first place the value's start appears in the raw text.

## Follow-ups

- Measure precision on the replay corpus (how many hits per 1,000 PRs, sampled and labelled) before considering SARIF output.
- Optional SARIF output (`forge data-secrets --sarif`) that a trusted job could pass to Security, if precision holds and the owner decides it should gate.
- More formats: VCR cassettes in Ruby YAML tags, `.properties` with `\` continuation, Jupyter widget state.
- More issuers (Azure, Twilio, SendGrid, npm, PyPI) once each format's shape is confirmed from the issuer's docs.
