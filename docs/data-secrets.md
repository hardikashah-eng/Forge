# Secrets in data files

`forge data-secrets` lists secret-looking values a pull request adds in **data files**: notebook outputs and sources, `.env` files and their templates (`.env.example`), YAML, JSON and TOML fixtures, HTTP captures (`.har`) and config files (`.ini`, `.cfg`, `.properties`, `.tfvars`, `.jsonl`). `forge score` shows the same list as a section of the scorecard.

It is **evidence only**: never scored, never gated, never part of the scorecard's fingerprint. Security still gates only on SARIF findings from CI ([security-checks.md](security-checks.md)).

## Why these files

Secret scanners read these files, but often poorly:

- repositories commonly exclude `tests/fixtures/`, `examples/` and notebooks from scanning to cut noise;
- a notebook stores each output as JSON strings, so a private key printed by a cell is one escaped line (`"-----BEGIN ... KEY-----\n", "MIIE..."`), not the multi-line block most rules expect;
- an `.env.example` that someone filled in from their own shell reads as documentation;
- an agent that runs a notebook to "check it works" saves whatever the cell printed, `os.environ` included.

## What it finds

| Rule | Matches |
|---|---|
| `private-key` | a `-----BEGIN … PRIVATE KEY-----` header **followed by a key body** (a header alone, as in docs, doesn't count) |
| `aws-access-key-id` | `AKIA…` / `ASIA…` key ids |
| `github-token`, `gitlab-token`, `slack-token`, `slack-webhook`, `stripe-live-key`, `google-api-key`, `openai-key`, `anthropic-key` | each issuer's documented token format |
| `url-password` | `scheme://user:password@host` where the host is a real domain (not `localhost`, a bare service name, or `example`/`test`/`local`/`internal`) |
| `secret-named-value` | a value under a key named like a secret (`*_TOKEN`, `password`, `apiKey`, `client_secret`, an `Authorization` header…) that looks generated: 16+ characters, letters and digits, no spaces, ≥ 3 bits of entropy per character |

Structured files are decoded first (JSON, YAML, TOML; HAR and Kubernetes-style `{name, value}` pairs are read as key and value). A file that doesn't parse is read line by line instead. Lock files and binary files are skipped; files over 5 MB are listed as not read.

### Left out on purpose

- **Placeholders:** `changeme`, `${VAR}`, `{{ var }}`, `<your-key>`, values with `example`, `dummy`, `fake`, `test`, `xxxx`, `1234`…, AWS's documented `…EXAMPLE` keys, SOPS `ENC[…]`, Vault and secret-manager references, UUIDs, values with four or fewer distinct characters.
- **Keys that name something else:** `TOKEN_URL`, `API_KEY_ID`, `password_hash`, `secret_name` and similar suffixes (`url`, `id`, `path`, `name`, `hash`, `ttl`…).
- **Source code.** Code is the scanners' home ground; `forge data-secrets` doesn't duplicate gitleaks on `.py` or `.ts`.
- **Moved values.** A value counts as added only if the PR's files hold more of it afterwards than before, so moving a fixture adds nothing. Values the PR removes are counted but not listed: they are still in the history.

## Output

The scorecard section and `forge data-secrets` show file, line, place (`cell 4, output 1`, `auth.apiKey`), file kind, rule and key. The value itself is **never** printed: at most the issuer's public prefix (`AKIA…`, `ghp_…`) and the length. `--json` gives every hit and a SHA-256 fingerprint of the report.

```bash
forge data-secrets --base origin/main            # Markdown, exit 0
forge data-secrets --base origin/main --json     # full report
forge data-secrets --base origin/main --fail-on any   # exit 1 on any hit (local or pre-push use)
forge score --base origin/main --no-data-secrets # leave the section out
```

The MCP tool `data_secret_report(repo_path, base, head)` returns the same report.

## When it finds one

Treat it as leaked: revoke or rotate it first, then replace it with a placeholder. Removing it in a later commit doesn't remove it from the branch's history. For a notebook, clear the outputs (`jupyter nbconvert --clear-output`) before committing.

If a hit is a false positive, change the value to an obvious placeholder. There is no allowlist file on purpose: an allowlist in the PR's own tree would let a PR hide its own hits.

Design record: [design/2026-12-21-data-secrets.md](design/2026-12-21-data-secrets.md).
