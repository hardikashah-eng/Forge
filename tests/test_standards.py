from pathlib import Path

from forge import standards


def test_defaults_load_for_python() -> None:
    loaded = standards.load("python")
    std = loaded.standards
    assert std.language == "python"
    assert "lint" in std.checks
    assert any(r.id == "py.no-bare-except" for r in std.active_rules())
    assert list(loaded.sources) == ["forge:python"]


def test_repo_override_replaces_rule_and_merges_checks(tmp_path: Path) -> None:
    override = tmp_path / ".forge" / "standards" / "python.yaml"
    override.parent.mkdir(parents=True)
    override.write_text(
        """
language: python
checks:
  lint: { per_file_ignores: { "tests/*": ["S101"] } }
rules:
  - id: py.no-print-in-library
    title: Log, don't print
    description: Library code uses logging.
    rationale: Changed to block for this repo.
    severity: block
    check: { ruff: [T201] }
    status: active
  - id: py.no-threads
    title: No threads
    description: No threading module.
    rationale: Example repo rule.
    severity: error
    check: { banned_imports: [threading] }
    status: active
""",
        encoding="utf-8",
    )
    loaded = standards.load("python", tmp_path)
    std = loaded.standards
    lint = std.checks["lint"]
    assert lint.select  # kept from the default
    assert lint.per_file_ignores == {"tests/*": ["S101"]}
    rules = {r.id: r for r in std.rules}
    assert rules["py.no-print-in-library"].severity == "block"
    assert "py.no-threads" in rules
    assert ".forge/standards/python.yaml" in loaded.sources
