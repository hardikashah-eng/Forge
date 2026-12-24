"""What a policy pack covers, and how a repo uses it: the evidence view of ``forge.packs``.

For each pack rule it says which clauses the rule maps to, how Forge checks it
(``automatic``: a linter or Forge's own banned-name check; ``manual``: listed on every PR
for a reviewer) and, for a repo, the rule's status after the repo's standards file is
applied. A safety assessor reads this to see what the gate does and doesn't check.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from forge import packs, rulecheck, standards


class PackRule(BaseModel):
    id: str
    title: str
    refs: list[str] = Field(default_factory=list)
    severity: str
    enforcement: str  # automatic | manual
    checked_by: list[str] = Field(default_factory=list)  # check keys Forge runs
    status: str  # shipped status, or the repo's effective status with repo_path
    supersedes: list[str] = Field(default_factory=list)


class PackView(BaseModel):
    pack: str
    version: str
    language: str
    title: str
    standard: str
    sha256: str
    enabled: bool | None = None  # None: no repo given
    rules: list[PackRule]
    superseded_defaults: list[str] = Field(default_factory=list)  # disabled in this repo


def _enforcement(language: str, check: dict[str, object]) -> tuple[str, list[str]]:
    keys = sorted(set(check) & (rulecheck.BUILTIN | rulecheck.RUNNER_KEYS.get(language, set())))
    return ("automatic" if keys else "manual"), keys


def view(name: str, repo_path: Path | None = None) -> PackView:
    """One pack's rules and coverage; with ``repo_path``, as that repo uses it."""
    pack, sha = packs.load(name)
    effective: dict[str, standards.Rule] = {}
    superseded: list[str] = []
    enabled: bool | None = None
    if repo_path is not None:
        loaded = standards.load(pack.language, repo_path)
        enabled = f"forge-pack:{name}" in loaded.sources
        effective = {r.id: r for r in loaded.standards.rules}
        superseded = sorted(r.id for r in loaded.standards.rules if r.status == "disabled"
                            and getattr(r, "superseded_by", None) in
                            {x["id"] for x in pack.rules})  # fmt: skip
    rules = []
    for raw in pack.rules:
        enforcement, keys = _enforcement(pack.language, raw.get("check", {}))
        status = str(raw.get("status", "proposed"))
        if enabled:
            status = effective[raw["id"]].status if raw["id"] in effective else "not loaded"
        elif enabled is False:
            status = "pack off"
        rules.append(PackRule(id=raw["id"], title=raw["title"], refs=raw.get("refs", []),
                              severity=raw["severity"], enforcement=enforcement,
                              checked_by=keys, status=status,
                              supersedes=raw.get("supersedes", [])))  # fmt: skip
    return PackView(pack=pack.pack, version=pack.version, language=pack.language,
                    title=pack.title, standard=pack.standard, sha256=sha, enabled=enabled,
                    rules=rules, superseded_defaults=superseded)  # fmt: skip


def markdown(v: PackView) -> str:
    """The pack view as a Markdown table, for a PR, a review or an assessor."""
    auto = sum(r.enforcement == "automatic" for r in v.rules)
    lines = [f"### {v.title} (`{v.pack}` {v.version})", ""]
    if v.enabled is False:
        lines += ["Not turned on in this repo (`packs:` in "
                  f"`.forge/standards/{v.language}.yaml`).", ""]  # fmt: skip
    lines += [f"{len(v.rules)} rules: {auto} checked automatically, "
              f"{len(v.rules) - auto} listed for a reviewer. Pack sha256 `{v.sha256[:12]}`.",
              "", "| Rule | Maps to | Severity | Checked | Status |",
              "|---|---|---|---|---|"]  # fmt: skip
    for r in v.rules:
        how = ", ".join(r.checked_by) if r.enforcement == "automatic" else "by a reviewer"
        lines.append(f"| `{r.id}` {r.title} | {'; '.join(r.refs) or '-'} | {r.severity} "
                     f"| {how} | {r.status} |")  # fmt: skip
    if v.superseded_defaults:
        lines += ["", "Default rules switched off because an active pack rule replaces them: "
                  + ", ".join(f"`{i}`" for i in v.superseded_defaults) + "."]  # fmt: skip
    lines += ["", "The mapping to clauses is Forge's own; check it against your copy of "
              f"{v.standard} before citing it as evidence."]  # fmt: skip
    return "\n".join(lines) + "\n"
