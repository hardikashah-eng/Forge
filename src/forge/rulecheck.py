"""Standards rules that Forge checks itself, for every language, from the code model:
``banned_includes``, ``banned_imports``, ``banned_symbols`` and ``banned_calls``.

These are static, need no external tool and behave the same for every language. Rules
whose ``check`` uses a tool the language's runner doesn't run are reported as not
enforced, rather than silently ignored.
"""

from __future__ import annotations

from pathlib import Path

from forge import codemodel
from forge.findings import Finding
from forge.runners import read_line
from forge.standards import Rule, Standards

BUILTIN = {"banned_includes", "banned_imports", "banned_symbols", "banned_calls"}
# check keys each language's runner enforces through its own tools
RUNNER_KEYS: dict[str, set[str]] = {
    "python": {"ruff", "mypy"},
    "go": {"go_vet"},
    "rust": {"clippy", "rustc"},
    "typescript": {"eslint", "tsc"},
    "cpp": {"clang_tidy", "compiler_flags"},
}


def not_enforced(language: str, standards: Standards) -> list[str]:
    # ``cmd`` rules would run commands from the repo; Forge lists them for a human instead
    known = BUILTIN | RUNNER_KEYS.get(language, set())
    return sorted(rule.id for rule in standards.active_rules() if not set(rule.check) & known)


def _token_sequences(path: str, text: str) -> tuple[list[tuple[str, int]], list[str]]:
    toks = codemodel.tokens(path, text, normalize_names=False)
    return toks, [t for t, _ in toks]


def _matches(rule: Rule, path: str, text: str) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    module = codemodel.parse(path, text)
    if module is None:
        return hits
    banned_modules = {str(x).strip("<>\"") for k in ("banned_includes", "banned_imports")
                      for x in rule.check.get(k, [])}  # fmt: skip
    for imported in sorted(module.imports):
        if imported.strip('<>"') in banned_modules or any(
            imported.startswith(b + ".") or imported.startswith(b + "/") for b in banned_modules
        ):
            line = next((i for i, ln in enumerate(text.splitlines(), 1) if imported.strip("<>")
                         in ln), 0)  # fmt: skip
            hits.append((line, f"imports {imported}"))
    toks, seq = _token_sequences(path, text)
    symbols = [str(s) for s in rule.check.get("banned_symbols", [])]
    calls = [str(s) for s in rule.check.get("banned_calls", [])]
    for wanted, need_call in [(s, False) for s in symbols] + [(c, True) for c in calls]:
        parts = [p for p in wanted.replace("::", " :: ").replace(".", " . ").split() if p]
        for i in range(len(seq) - len(parts) + 1):
            if seq[i : i + len(parts)] != parts:
                continue
            if need_call and (i + len(parts) >= len(seq) or seq[i + len(parts)] not in ("(", "!")):
                continue
            hits.append((toks[i][1], f"uses {wanted}"))
    return hits


def check(root: Path, files: list[str], standards: Standards) -> list[Finding]:
    findings: list[Finding] = []
    rules = [r for r in standards.active_rules() if set(r.check) & BUILTIN]
    # A hit counts once, under the first rule that claims it (e.g. two policy packs both
    # banning malloc), as linter findings do in compliance._classify.
    seen: set[tuple[str, int, str]] = set()
    for path in files:
        try:
            text = (root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for rule in rules:
            if not rule.applies_to(path):
                continue
            for line, what in _matches(rule, path, text):
                if (path, line, what) in seen:
                    continue
                seen.add((path, line, what))
                findings.append(
                    Finding(
                        kind="rule",
                        tool="forge-rules",
                        code=rule.id,
                        path=path,
                        line=line,
                        message=f"{rule.title}: {what}",
                        snippet=read_line(root, path, line),
                        rule_id=rule.id,
                        severity=rule.severity,
                        tier="hygiene" if rule.severity in ("warning", "info") else "defect",
                    )
                )
    return findings
