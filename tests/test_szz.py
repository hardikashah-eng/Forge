"""SZZ labels: a fix is traced back to the PR that wrote the lines it changed."""

import json
from pathlib import Path

import pytest

from forge import cli, outcomes, szz
from tests.test_outcomes import _commit, _git

PRICE = (
    "def total_price(order_items, discount_rate):\n"
    "    subtotal_amount = sum(item.unit_price * item.quantity for item in order_items)\n"
    "    return subtotal_amount * (1 + discount_rate)\n"
)
PRICE_FIXED = PRICE.replace("(1 + discount_rate)", "(1 - discount_rate)")
HELPER = "def shipping_cost(weight_in_kilograms):\n    return 5 + weight_in_kilograms * 2\n"


def _init(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@e.com"],
                 ["config", "user.name", "t"]):  # fmt: skip
        _git(repo, *args)
    return repo


def _labels(repo: Path, sha: str, window_days: int = 1) -> set[tuple[str, str]]:
    ledger = outcomes.label(repo, window_days=window_days, fixed_forward_days=0)
    return {(lab.level, lab.by) for o in ledger if o.sha == sha for lab in o.labels}


@pytest.fixture
def shop(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A bug written in #2, reformatted in #3, moved to another file in #4, fixed in #6."""
    repo = _init(tmp_path)
    s = {"init": _commit(repo, 0, "Initial (#1)", {"shop.py": HELPER, "README.md": "shop\n"})}
    s["bug"] = _commit(repo, 10, "Add order pricing (#2)", {"shop.py": HELPER + "\n\n" + PRICE})
    spaced = (
        PRICE.replace("sum(item.unit_price", "sum( item.unit_price")
        .replace("order_items)\n", "order_items )\n")
        .replace("amount * (1", "amount*(1")
    )
    s["format"] = _commit(repo, 20, "Format pricing (#3)", {"shop.py": HELPER + "\n\n" + spaced})
    s["move"] = _commit(repo, 30, "Move pricing into its own module (#4)",
                        {"shop.py": HELPER, "pricing.py": spaced})  # fmt: skip
    s["tests"] = _commit(
        repo,
        40,
        "Add pricing tests (#5)",
        {"tests/test_pricing.py": "def test_total():\n    assert compute_expected_total() == 90\n"},
    )
    fixed = spaced.replace("(1 + discount_rate)", "(1 - discount_rate)")
    s["fix"] = _commit(repo, 50, "Fix discounts that raised the price (#6)", {
        "pricing.py": fixed,
        "tests/test_pricing.py": "def test_total():\n    assert compute_expected_total() == 80\n",
    })  # fmt: skip
    return repo, s


def test_a_bug_written_in_one_pr_and_fixed_in_another_labels_the_first(
    shop: tuple[Path, dict[str, str]],
) -> None:
    repo, s = shop
    assert ("L3", s["fix"][:12]) in _labels(repo, s["bug"])
    links = outcomes.szz_links(repo)
    assert [(k.target, k.fix, k.reason, k.path) for k in links] == [
        (s["bug"], s["fix"], "title", "pricing.py")
    ]
    link = links[0]
    assert "(1 + discount_rate)" in link.text and link.lag_days == 40
    assert (link.target_pr, link.fix_pr, link.origin_path) == ("#2", "#6", "shop.py")


def test_whitespace_and_move_only_prs_are_looked_through(
    shop: tuple[Path, dict[str, str]],
) -> None:
    repo, s = shop
    assert not _labels(repo, s["format"])  # only spaces changed
    assert not _labels(repo, s["move"])  # only moved the function to another file


def test_test_file_lines_are_not_blamed(shop: tuple[Path, dict[str, str]]) -> None:
    repo, s = shop
    assert not _labels(repo, s["tests"])
    assert szz.is_test_path("tests/test_pricing.py") and szz.is_test_path("pkg/x_test.go")
    assert szz.is_test_path("web/src/cart.spec.ts") and not szz.is_test_path("src/testify.py")


def test_fixes_that_change_only_whitespace_comments_or_moves_blame_nothing(
    tmp_path: Path,
) -> None:
    repo = _init(tmp_path)
    _commit(repo, 0, "Initial (#1)", {"a.py": HELPER + "# shipping\n" + "\n\n" + PRICE})
    tidy = HELPER + "# shipping costs\n" + "\n\n" + PRICE.replace("(1 + ", "( 1 + ")
    fix = _commit(repo, 10, "Fix comment and spacing (#2)", {"a.py": tidy})
    moved = PRICE.replace("(1 + ", "( 1 + ") + "\n\n" + HELPER
    fix2 = _commit(repo, 20, "Fix ordering (#3)", {"a.py": moved})
    assert szz.trace(repo, fix + "^", fix, (".py",)) == []
    assert szz.trace(repo, fix2 + "^", fix2, (".py",)) == []
    assert outcomes.szz_links(repo) == []


def test_a_revert_labels_the_reverted_pr_once(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _commit(repo, 0, "Initial (#1)", {"shop.py": HELPER})
    bad = _commit(repo, 5, "Add pricing (#2)", {"shop.py": HELPER + "\n\n" + PRICE})
    revert = _commit(repo, 9, f'Revert "Add pricing" (#3)\n\nThis reverts commit {bad}.',
                     {"shop.py": HELPER})  # fmt: skip
    assert _labels(repo, bad, window_days=30) == {("L1", revert[:12])}  # L1, and no duplicate L3
    blamed = {origin.sha for _, origin in szz.trace(repo, revert + "^", revert, (".py",))}
    assert blamed == {bad}  # SZZ on the revert does find it
    assert outcomes.szz_links(repo) == []


def test_issue_linked_fixes_count_and_feature_closes_do_not(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _commit(repo, 0, "Initial (#1)", {"shop.py": HELPER})
    bug = _commit(repo, 5, "Add pricing (#2)", {"shop.py": HELPER + "\n\n" + PRICE})
    feature = _commit(repo, 6, "Add shipping zones (#3)",
                      {"zones.py": "ZONE_RATES_BY_REGION = {'eu': 3, 'us': 5}\n"})  # fmt: skip
    fix = _commit(repo, 9, "Handle discounts (#4)\n\nCloses #12",
                  {"shop.py": HELPER + "\n\n" + PRICE_FIXED,
                   "zones.py": "ZONE_RATES_BY_REGION = {'eu': 4, 'us': 5}\n"})  # fmt: skip
    assert outcomes.szz_links(repo) == []  # "Closes" alone could be a feature
    links = outcomes.szz_links(repo, bug_issues=frozenset({12}))
    assert {(k.target, k.reason) for k in links} == {(bug, "bug-issue"), (feature, "bug-issue")}
    assert all(k.fix == fix for k in links)
    assert szz.issue_reason("Fixes #12") == "fixes-issue"
    assert szz.issue_reason("fixed owner/repo#7 and closes #8", [8]) == "bug-issue"
    assert szz.issue_reason("Closes #8") is None and szz.issue_reason("prefix #8") is None


def test_rename_only_hunks_are_refactoring_but_switching_variables_is_not() -> None:
    old = {"total", "subtotal", "items"}
    assert szz.rename_only(["    return total"], ["    return grand_total"], old,
                           {"grand_total", "subtotal", "items"})  # fmt: skip
    # switching to a variable that already existed changes behaviour
    assert not szz.rename_only(["    return total"], ["    return subtotal"], old,
                               {"subtotal", "items"})  # fmt: skip
    assert not szz.rename_only(["    return a + b"], ["    return a - b"], {"a", "b"}, {"a", "b"})
    assert not szz.rename_only(["if x:"], ["while x:"], {"x"}, {"x"})


def test_a_rename_only_fix_hunk_is_not_blamed(tmp_path: Path) -> None:
    repo = _init(tmp_path)
    _commit(repo, 0, "Initial (#1)", {"a.py": PRICE})
    renamed = PRICE.replace("subtotal_amount", "items_subtotal")
    fix = _commit(repo, 10, "Fix naming (#2)", {"a.py": renamed})
    assert szz.trace(repo, fix + "^", fix, (".py",)) == []


def test_the_cutoff_keeps_later_fixes_out_and_never_rewrites_earlier_links(
    shop: tuple[Path, dict[str, str]],
) -> None:
    repo, s = shop
    assert outcomes.szz_links(repo, head=s["tests"]) == []  # the fix came after the cutoff
    at_fix = outcomes.szz_links(repo, head=s["fix"])
    _commit(repo, 60, "Rewrite pricing (#7)", {"pricing.py": "PRICES = {}\n"})
    _commit(repo, 70, "Fix the rewrite (#8)", {"pricing.py": "PRICES = {'a': 1}\n"})
    later = outcomes.szz_links(repo)
    assert at_fix and all(link in later for link in at_fix)
    assert len(later) > len(at_fix)


def test_links_digest_and_audit_sheet_are_deterministic(
    shop: tuple[Path, dict[str, str]],
) -> None:
    repo, s = shop
    _commit(repo, 60, "Add a second bug (#7)", {"shop.py": HELPER.replace("5 +", "50 +")})
    _commit(repo, 70, "Fix shipping cost (#8)", {"shop.py": HELPER})
    first, second = outcomes.szz_links(repo), outcomes.szz_links(repo)
    assert first == second and szz.digest(first) == szz.digest(list(reversed(second)))
    assert len({(k.target, k.fix) for k in first}) == 2
    rows = szz.audit_rows(first, sample=2, seed=3)
    assert rows == szz.audit_rows(list(reversed(first)), sample=2, seed=3)
    one = szz.audit_rows(first, sample=1, seed=3)
    assert one[0] in rows  # a larger sample contains the smaller one
    sheet = szz.write_audit(rows)
    assert sheet.splitlines()[0] == ",".join(szz.AUDIT_COLUMNS)
    assert {r["fix_pr"] for r in rows} == {"#6", "#8"} and all(not r["verdict"] for r in rows)


def test_agreement_scores_a_filled_sheet() -> None:
    rows = [dict.fromkeys(szz.AUDIT_COLUMNS, "") for _ in range(6)]
    for row, verdict in zip(rows, ["yes", "Y", "yes", "no", "unsure", ""], strict=True):
        row["verdict"] = verdict
    result = szz.agreement(szz.write_audit(rows))
    assert (result.judged, result.agree, result.disagree, result.unsure, result.blank) == (
        4, 3, 1, 1, 1)  # fmt: skip
    assert result.rate == 0.75 and result.low is not None and result.high is not None
    assert result.low < 0.75 < result.high
    assert szz.agreement(szz.write_audit([])).rate is None


def test_cli_writes_the_sheet_and_scores_it(
    shop: tuple[Path, dict[str, str]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, s = shop
    out, links = tmp_path / "audit.csv", tmp_path / "links.jsonl"
    issues = tmp_path / "bugs.txt"
    issues.write_text("#12\n", encoding="utf-8")
    code = cli.main(["szz-audit", str(repo), "--out", str(out), "--links-out", str(links),
                     "--bug-issues", str(issues)])  # fmt: skip
    assert code == 0
    assert json.loads(links.read_text().splitlines()[0])["target"] == s["bug"]
    assert "digest " in capsys.readouterr().err
    sheet = out.read_text().replace(",,\n", ",yes,\n")
    out.write_text(sheet)
    assert cli.main(["szz-agreement", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["agree"] == 1
