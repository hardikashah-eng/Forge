## What this changes

## Checklist
- [ ] README: only my roadmap step's paragraph under *By roadmap step* changed, written as it reads after merge ([CONTRIBUTING.md](../CONTRIBUTING.md))
- [ ] New code in new modules (`commands/`, `mcp_tools/`, `dimensions/`), not in `cli.py`, `mcp_server.py` or other features' files
- [ ] Docs updated (`docs/`), and a new spec *version* added instead of editing a locked one
- [ ] `ruff check`, `ruff format --check`, `mypy src tests` and `pytest` pass
- [ ] Any change to how tests run, or to the gate workflows, is declared with a `Forge-Test-Change:` trailer
