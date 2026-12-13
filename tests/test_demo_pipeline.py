"""End-to-end: parse -> classify -> analyse the synthetic exports and compare with the generator's truth."""
from collections import Counter
from decimal import Decimal as D

from hishob.cli import main
from hishob.models import CARD_PAYMENT, INCOME, SPENDING, TRANSFER
from hishob.report_pdf import build_pdf


def test_every_file_recognised_and_row_counts_match(demo):
    assert not demo.loaded.unrecognised and not demo.loaded.unmapped_accounts
    assert {f.name: f.rows for f in demo.loaded.files} == demo.truth["files"]
    assert len(demo.loaded.transactions) == demo.truth["n_transactions"]


def test_every_row_gets_the_intended_kind_and_category(demo):
    """The strongest check: row-for-row agreement with what the generator meant each row to be."""
    got = Counter((t.date.isoformat(), t.account, str(t.amount), t.kind, t.category) for t in demo.loaded.transactions)
    want = Counter((r["date"], r["account"], r["amount"], r["kind"], r["category"]) for r in demo.truth["rows"])
    assert got == want, f"missing: {list((want - got).items())[:5]} unexpected: {list((got - want).items())[:5]}"


def test_headline_totals_match_truth(demo):
    a, t = demo.analysis, demo.truth
    assert a.income == D(t["income"])
    assert a.spending == D(t["spending"])
    assert a.invested == D(t["invested"])
    assert (a.transfer_count, a.transfer_volume) == (t["transfer_count"], D(t["transfer_volume"]))
    assert (a.card_payment_count, a.card_payment_volume) == (t["card_payment_count"], D(t["card_payment_volume"]))


def test_category_table_adds_up_to_total_spending(demo):
    a = demo.analysis
    assert sum(v for _, v in a.spend_by_category) + a.credits_net == a.spending
    assert "Shared costs (Tikkie)" in a.credit_categories      # the trip settle-up exceeds that category's spend
    for cat, v in a.spend_by_category:
        assert str(v) == demo.truth["spend_by_category"][cat]


def test_internal_moves_and_card_repayments_never_count(demo):
    txs = demo.loaded.transactions
    assert all(t.kind == TRANSFER for t in txs if t.counterparty_own)
    assert all(t.kind == CARD_PAYMENT for t in txs if "EXAMPLE CARD SERVICES" in t.counterparty_name.upper() or "BEDANKT" in t.description.upper())
    assert demo.analysis.income == sum(t.amount for t in txs if t.kind == INCOME)


def test_amex_statements_reconcile_with_next_repayment(demo):
    amex = [t for t in demo.loaded.transactions if t.source == "amex"]
    by_file: dict[str, list] = {}
    for t in amex:
        by_file.setdefault(t.source_file, []).append(t)
    files = sorted(by_file, key=lambda f: min(t.date for t in by_file[f]))
    pairs = 0
    for prev, nxt in zip(files, files[1:]):
        charges = -sum(t.amount for t in by_file[prev] if t.kind != CARD_PAYMENT)
        pay = sum(t.amount for t in by_file[nxt] if t.kind == CARD_PAYMENT)
        assert charges == pay, (prev, charges, pay)
        pairs += 1
    assert pairs == 11


def test_one_offs_present_for_later_features(demo):
    big = [(t.merchant, t.amount) for t in demo.loaded.transactions if t.kind == SPENDING and t.amount <= D("-1000") and t.category == "Shopping"]
    assert big == [("Coolblue", D("-1349.00"))]
    assert dict(demo.analysis.income_by_category)["Gifts received"] == D("1000.00")


def test_uncategorised_examples_exist_for_the_inbox(demo):
    names = {r.merchant for r in demo.analysis.uncategorised}
    assert {"Time Out Market", "Pastelaria Belem", "Loja Do Mercado"} <= names


def test_partial_months(demo):
    flags = {m.month: m.partial for m in demo.analysis.months}
    assert flags["2024-12"] and flags["2025-12"] and not flags["2025-06"]


def test_recurring_detection_finds_the_subscriptions_and_fixed_costs(demo):
    names = {r.merchant for r in demo.analysis.recurring}
    assert {"Rent", "Amex membership fee", "Amazon Prime"} <= names


def test_pdf_builds(demo, tmp_path):
    out = build_pdf(demo.analysis, tmp_path / "r.pdf")
    assert out.read_bytes()[:5] == b"%PDF-" and out.stat().st_size > 30_000


def test_console_output_never_contains_transaction_content(demo, tmp_path, capsys):
    rc = main(["--input", str(demo.dir), "--env", str(demo.dir / "demo.env"), "--out", str(tmp_path / "x.pdf")])
    out = capsys.readouterr()
    assert rc == 0
    text = (out.out + out.err).lower()
    for secret in ("albert heijn", "alex example", "northwind", "jamie", "harbor", "nl00"):
        assert secret not in text
    assert "report written" in text


def test_overlap_export_is_ignored_by_default(demo):
    assert (demo.dir / "overlap" / "salary_and_current_accounts_late.csv").is_file()
    assert all("overlap" not in f.name for f in demo.loaded.files)


def test_largest_expenses_skip_recurring_payments(demo):
    a = demo.analysis
    steady = {r.merchant for r in a.recurring}
    assert a.largest and not any(t.merchant in steady for t in a.largest)
    assert a.largest[0].merchant == "Coolblue" and a.largest[0].amount == D("-1349.00")


def test_files_are_listed_chronologically_and_named_generically(demo):
    names = [f.name for f in demo.analysis.files]
    cards = [n for n in names if n.startswith("card_statement_")]
    assert cards == [f"card_statement_{m}.csv" for m in
                     ("january february march april may june july august september october november december").split()]
    assert names[-1] == "spare_account.csv"                      # the header-only file has no rows, so it goes last
    assert not any(c.isdigit() for n in names for c in n)        # no dates or numbers in the demo file names
