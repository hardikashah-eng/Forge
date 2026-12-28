"""Standards rules that Forge checks itself, for every language, from the code model:
``banned_includes``, ``banned_imports``, ``banned_symbols`` and ``banned_calls``.

These are static, need no external tool and behave the same for every language. Rules
whose ``check`` uses a tool the language's runner doesn't run are reported as not
enforced, rather than silently ignored.
"""

from __future__ import annotations

import ast
from pathlib import Path

from forge import codemodel, pyast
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
    "javascript": {"eslint", "tsc"},
    "cpp": {"clang_tidy", "compiler_flags"},
}


def not_enforced(language: str, standards: Standards) -> list[str]:
    # ``cmd`` rules would run commands from the repo; Forge lists them for a human instead
    known = BUILTIN | RUNNER_KEYS.get(language, set())
    return sorted(rule.id for rule in standards.active_rules() if not set(rule.check) & known)


def _token_sequences(path: str, text: str) -> tuple[list[tuple[str, int]], list[str]]:
    toks = codemodel.tokens(path, text, normalize_names=False)
    return toks, [t for t, _ in toks]


def _is_banned(imported: str, banned_modules: set[str]) -> bool:
    return imported.strip('<>"') in banned_modules or any(
        imported.startswith(b + ".") or imported.startswith(b + "/") for b in banned_modules
    )


def _python_statements(path: str, text: str) -> list[tuple[int, set[str]]] | None:
    """Each Python import statement's line and the modules it imports; None if unparsable."""
    tree = pyast.parse(text)
    if tree is None:
        return None
    module_name = pyast.module_name(path)
    is_package = path.endswith("__init__.py")
    out: list[tuple[int, set[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            single = ast.Module(body=[node], type_ignores=[])
            out.append((node.lineno, pyast.imports(single, module_name, is_package)))
    return sorted(out, key=lambda item: item[0])


def _import_hits(
    path: str, text: str, imports: set[str], banned_modules: set[str], code_lines: set[int]
) -> list[tuple[int, str]]:
    """Hits for banned imports, each on the line of the statement that makes it.

    Python statements come from its syntax tree: one hit per statement, so ``from m import x``
    is one hit on its own line. Elsewhere the line is the first one holding the import outside
    comments (falling back to any line), so a comment naming the module isn't taken for it.
    """
    statements = _python_statements(path, text) if codemodel.language_of(path) == "python" else None
    if statements is not None:
        hits: list[tuple[int, str]] = []
        for line, names in statements:
            matched = sorted((n for n in names if _is_banned(n, banned_modules)), key=len)
            if matched:
                hits.append((line, f"imports {matched[0]}"))
        return hits
    lines = text.splitlines()
    hits = []
    for imported in sorted(imports):
        if not _is_banned(imported, banned_modules):
            continue
        needle = imported.strip("<>")
        holding = [i for i, ln in enumerate(lines, 1) if needle in ln]
        line = next((i for i in holding if i in code_lines), holding[0] if holding else 0)
        hits.append((line, f"imports {imported}"))
    return hits


def _matches(rule: Rule, path: str, text: str) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    module = codemodel.parse(path, text)
    if module is None:
        return hits
    banned_modules = {str(x).strip("<>\"") for k in ("banned_includes", "banned_imports")
                      for x in rule.check.get(k, [])}  # fmt: skip
    toks, seq = _token_sequences(path, text)
    if banned_modules:
        code_lines = {line for _, line in toks}
        hits += _import_hits(path, text, module.imports, banned_modules, code_lines)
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
