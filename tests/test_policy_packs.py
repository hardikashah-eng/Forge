from pathlib import Path
from typing import Any

import pytest

from forge import cli, packreport, packs, rulecheck, standards
from forge.standards import Rule, Standards


def _override(root: Path, language: str, text: str) -> None:
    path = root / ".forge" / "standards" / f"{language}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_shipped_packs_are_valid_rules_with_refs() -> None:
    assert {"misra-cpp-2023", "iso26262-cpp"} <= set(packs.available())
    defaults = {r.id for r in standards.load("cpp").standards.rules}
    for name in packs.available():
        pack, sha = packs.load(name)
        assert len(sha) == 64
        for raw in pack.rules:
            rule = Rule.model_validate(raw)
            assert rule.id.split(".")[0] in name, "pack rule ids carry the pack's prefix"
            assert raw.get("refs"), f"{rule.id} must name the clauses it maps to"
            assert "status" not in raw, "pack rules ship as proposed; the repo turns them on"
            assert set(raw.get("supersedes", [])) <= defaults, f"{rule.id} supersedes no default"


def test_no_pack_is_on_unless_the_repo_says_so(tmp_path: Path) -> None:
    plain = standards.load("cpp", tmp_path)
    assert not any(k.startswith("forge-pack:") for k in plain.sources)
    _override(tmp_path, "cpp", "language: cpp\n")
    rules = standards.load("cpp", tmp_path).standards.rules
    assert not any(getattr(r, "pack", None) for r in rules)


def test_turning_a_pack_on_adds_rules_as_proposed_and_changes_no_active_rule(
    tmp_path: Path,
) -> None:
    before = {r.id for r in standards.load("cpp").standards.active_rules()}
    _override(tmp_path, "cpp", "language: cpp\npacks: [misra-cpp-2023]\n")
    loaded = standards.load("cpp", tmp_path)
    rules = {r.id: r for r in loaded.standards.rules}
    assert rules["misra-cpp-2023.no-goto"].status == "proposed"
    assert (rules["misra-cpp-2023.no-goto"].model_extra or {}).get("pack") == "misra-cpp-2023"
    assert {r.id for r in loaded.standards.active_rules()} == before
    assert "forge-pack:misra-cpp-2023" in loaded.sources
    assert list(loaded.sources)[-1] == ".forge/standards/cpp.yaml"


def test_active_pack_rule_supersedes_the_default_it_replaces(tmp_path: Path) -> None:
    _override(tmp_path, "cpp", "language: cpp\npacks: [{pack: misra-cpp-2023, status: active}]\n")
    rules = {r.id: r for r in standards.load("cpp", tmp_path).standards.rules}
    assert rules["cpp.no-c-style-casts"].status == "disabled"
    superseded_by = (rules["cpp.no-c-style-casts"].model_extra or {}).get("superseded_by")
    assert superseded_by == "misra-cpp-2023.no-c-style-casts"
    assert rules["misra-cpp-2023.no-c-style-casts"].status == "active"
    # the shipped default for using-namespace is untouched: nothing in the pack replaces it
    assert rules["cpp.no-using-namespace-in-headers"].status == "active"


def test_a_proposed_pack_rule_never_switches_a_default_off(tmp_path: Path) -> None:
    _override(tmp_path, "cpp", "language: cpp\npacks: [misra-cpp-2023, iso26262-cpp]\n")
    rules = {r.id: r for r in standards.load("cpp", tmp_path).standards.rules}
    assert rules["cpp.no-raw-malloc"].status == "active"
    assert rules["cpp.no-c-style-casts"].status == "active"


def test_per_rule_status_wins_and_repo_rules_win_over_packs(tmp_path: Path) -> None:
    _override(
        tmp_path,
        "cpp",
        """
language: cpp
packs:
  - pack: iso26262-cpp
    status: active
    rules: { iso26262.no-global-variables: disabled }
rules:
  - id: iso26262.no-recursion
    title: No recursion
    description: Repo's own wording.
    rationale: Raised to block for this repo.
    severity: block
    check: { clang_tidy: [misc-no-recursion] }
    status: active
  - id: cpp.no-raw-malloc
    title: No malloc/free
    description: Kept on by the repo.
    rationale: The repo re-enables it by id.
    severity: error
    check: { banned_calls: [malloc, calloc, realloc, free] }
    status: active
""",
    )
    rules = {r.id: r for r in standards.load("cpp", tmp_path).standards.rules}
    assert rules["iso26262.no-global-variables"].status == "disabled"
    assert rules["iso26262.init-variables"].status == "active"
    assert rules["iso26262.no-recursion"].severity == "block"
    assert rules["cpp.no-raw-malloc"].status == "active"  # the repo's own rule wins


@pytest.mark.parametrize(
    ("packs_yaml", "message"),
    [
        ("[no-such-pack]", "unknown policy pack"),
        ("[misra-cpp-2023, misra-cpp-2023]", "listed twice"),
        ("[{pack: misra-cpp-2023, rules: {misra-cpp-2023.nope: active}}]", "has no rules"),
        ("[{pack: misra-cpp-2023, status: on}]", "bad `packs` entry"),
        ("misra-cpp-2023", "must be a list"),
    ],
)
def test_bad_pack_settings_fail_loudly(tmp_path: Path, packs_yaml: str, message: str) -> None:
    _override(tmp_path, "cpp", f"language: cpp\npacks: {packs_yaml}\n")
    with pytest.raises(packs.PackError, match=message):
        standards.load("cpp", tmp_path)


def test_a_pack_for_another_language_is_refused(tmp_path: Path) -> None:
    _override(tmp_path, "python", "language: python\npacks: [misra-cpp-2023]\n")
    with pytest.raises(packs.PackError, match="is for cpp, not python"):
        standards.load("python", tmp_path)


def test_active_packs_never_claim_one_linter_code_twice_with_different_severity(
    tmp_path: Path,
) -> None:
    # The first active rule that names a code takes its findings (compliance._classify), so
    # two packs that share a code must agree on severity or the order would change a verdict.
    _override(
        tmp_path,
        "cpp",
        """
language: cpp
packs:
  - { pack: misra-cpp-2023, status: active }
  - { pack: iso26262-cpp, status: active }
""",
    )
    seen: dict[tuple[str, str], str] = {}
    for rule in standards.load("cpp", tmp_path).standards.active_rules():
        for tool, codes in rule.check.items():
            for code in codes if isinstance(codes, list) else []:
                key = (tool, str(code))
                if key in seen and tool not in rulecheck.BUILTIN:
                    assert seen[key] == rule.severity, f"{key} claimed with two severities"
                seen.setdefault(key, rule.severity)


def test_one_hit_counts_once_when_two_rules_ban_it(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("import threading\n", encoding="utf-8")
    rule: dict[str, Any] = {"title": "No threads", "description": "d", "rationale": "r",
                            "severity": "error", "check": {"banned_imports": ["threading"]},
                            "status": "active"}  # fmt: skip
    std = Standards(language="python", files=["**/*.py"],
                    rules=[Rule.model_validate({"id": i, **rule}) for i in ("a", "b")])  # fmt: skip
    found = rulecheck.check(tmp_path, ["app.py"], std)
    assert [f.rule_id for f in found] == ["a"]


def test_manual_pack_rules_are_listed_as_not_enforced(tmp_path: Path) -> None:
    _override(tmp_path, "cpp", "language: cpp\npacks: [{pack: iso26262-cpp, status: active}]\n")
    std = standards.load("cpp", tmp_path).standards
    missing = rulecheck.not_enforced("cpp", std)
    assert {"iso26262.single-entry-exit", "iso26262.concurrency-reviewed"} <= set(missing)
    assert "iso26262.no-recursion" not in missing


def test_pack_view_shows_coverage_and_repo_status(tmp_path: Path) -> None:
    shipped = packreport.view("misra-cpp-2023")
    assert shipped.enabled is None
    manual = [r.id for r in shipped.rules if r.enforcement == "manual"]
    assert manual == ["misra-cpp-2023.no-undefined-behaviour"]
    assert "Rule 21.6.1" in packreport.markdown(shipped)

    assert packreport.view("misra-cpp-2023", tmp_path).enabled is False
    _override(tmp_path, "cpp", "language: cpp\npacks: [{pack: misra-cpp-2023, status: active}]\n")
    used = packreport.view("misra-cpp-2023", tmp_path)
    assert used.enabled is True
    assert {r.status for r in used.rules} == {"active"}
    assert "cpp.no-raw-malloc" in used.superseded_defaults


def test_forge_packs_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["packs"]) == 0
    out = capsys.readouterr().out
    assert "misra-cpp-2023" in out and "iso26262-cpp" in out
    assert cli.main(["packs", "iso26262-cpp", "--json"]) == 0
    assert '"standard": "ISO 26262-6:2018"' in capsys.readouterr().out
    assert cli.main(["packs", "nope"]) == 2
