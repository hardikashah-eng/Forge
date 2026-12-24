"""propose-standards reads ruff prefixes as ruff does: a prefix stops at the linter's name.

``E`` is pycodestyle and doesn't reach eradicate's ``ERA001``; ``S`` is bandit and doesn't
reach flake8-simplify's ``SIM108``; ``F`` is pyflakes and doesn't reach ``FBT003``.
"""

import subprocess
from pathlib import Path

import pytest

from forge import adopt
from forge.standards import Tiers


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _propose(tmp_path: Path, pyproject: str) -> adopt.LanguageProposal:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@e.com")
    _git(repo, "config", "user.name", "t")
    (repo / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    return adopt.propose(repo).languages["python"]


def _status(proposal: adopt.LanguageProposal, value: str) -> tuple[str, str]:
    (entry,) = [e for e in proposal.entries if str(e.value) == value]
    return entry.status, entry.note


def _ignore(proposal: adopt.LanguageProposal) -> list[str]:
    lint = proposal.override.get("checks", {}).get("lint", {})
    return list(lint.get("ignore", []))


OTHER_LINTERS = ["SIM108", "BLE001", "FBT003", "ERA001", "ISC001", "EM101", "PTH123"]


@pytest.mark.parametrize("code", OTHER_LINTERS)
def test_ignoring_a_linter_forge_does_not_run_is_not_needed(tmp_path: Path, code: str) -> None:
    # Forge runs E, F, B, I, UP and S. SIM, BLE, FBT, ERA, ISC, EM and PTH only share a first
    # letter with them: ignoring them neither loosens a defect check nor belongs in the file.
    proposal = _propose(tmp_path, f'[tool.ruff.lint]\nignore = ["{code}"]\n')
    status, note = _status(proposal, code)
    assert status == "not-needed", note
    assert code not in _ignore(proposal)


def test_ignores_of_forge_linters_are_still_judged(tmp_path: Path) -> None:
    text = '[tool.ruff.lint]\nignore = ["E501", "S101", "B008", "E722", "F"]\n'
    proposal = _propose(tmp_path, text)
    assert _status(proposal, "E501")[0] == "adopted"  # cosmetic
    assert _status(proposal, "S101")[0] == "adopted"  # hygiene
    assert _status(proposal, "B008")[0] == "review"  # defect
    assert _status(proposal, "F")[0] == "review"  # all of pyflakes
    assert _status(proposal, "E722")[0] == "kept"  # a Forge rule names it
    assert _ignore(proposal) == ["E501", "S101"]


def test_a_select_that_swaps_pyflakes_for_fbt_leaves_pyflakes_out(tmp_path: Path) -> None:
    # FBT isn't part of F: the repo runs no pyflakes check at all, and the proposal says so.
    text = '[tool.ruff.lint]\nselect = ["E", "FBT", "B", "I", "UP", "S", "SIM"]\n'
    proposal = _propose(tmp_path, text)
    status, note = _status(proposal, "F")
    assert status == "review"
    assert "left out by the repo's select" in note
    assert not any(e.note == "selects everything Forge runs" for e in proposal.entries)


def test_a_select_with_eradicate_but_no_pycodestyle_leaves_the_whole_family_out(
    tmp_path: Path,
) -> None:
    text = '[tool.ruff.lint]\nselect = ["ERA", "F", "B", "I", "UP", "S"]\n'
    proposal = _propose(tmp_path, text)
    assert _status(proposal, "E")[0] == "review"  # E7 and E9 are defect-tier
    assert not any(str(e.value).startswith("E") and e.value != "E" for e in proposal.entries)
    assert _ignore(proposal) == []


def test_a_select_naming_part_of_a_family_still_lists_the_parts_it_leaves_out(
    tmp_path: Path,
) -> None:
    text = '[tool.ruff.lint]\nselect = ["E4", "E7", "E9", "F", "B", "I", "UP", "S"]\n'
    proposal = _propose(tmp_path, text)
    assert {str(e.value) for e in proposal.entries} == {"E1", "E2", "E3", "E5"}
    assert sorted(_ignore(proposal)) == ["E1", "E2", "E3", "E5"]


def test_loosened_tier_stops_at_the_linter_name() -> None:
    tiers = Tiers(cosmetic=["SIM"], hygiene=["S101"], defect=["S", "F"], evidence=[])
    assert adopt.loosened_tier("SIM108", "prefix", tiers) == "cosmetic"
    assert adopt.loosened_tier("FBT003", "prefix", tiers) == "hygiene"  # the default
    assert adopt.loosened_tier("S101", "prefix", tiers) == "hygiene"
    assert adopt.loosened_tier("S", "prefix", tiers) == "defect"
    assert adopt.loosened_tier("ALL", "prefix", tiers) == "defect"


def test_pylint_categories_follow_the_linter_name() -> None:
    tiers = Tiers(cosmetic=[], hygiene=["PLR"], defect=["PLE"], evidence=[])
    assert adopt.loosened_tier("PL", "prefix", tiers) == "defect"  # PL reaches PLE and PLR
    assert adopt.loosened_tier("PLR0913", "prefix", tiers) == "hygiene"


def test_glob_and_exact_codes_keep_their_meaning() -> None:
    tiers = Tiers(cosmetic=[], hygiene=["modernize-"], defect=["bugprone-"], evidence=[])
    assert adopt.loosened_tier("bugprone-*", "glob", tiers) == "defect"
    assert adopt.loosened_tier("modernize-use-auto", "exact", tiers) == "hygiene"
