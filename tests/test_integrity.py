"""B5: integrity checks. Synthetic demo data only; each test damages a copy of it in one specific way."""
import random
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

from hishob import integrity
from hishob.models import CARD_PAYMENT


def txs(demo):
    return [replace(t) for t in demo.loaded.transactions]        # copies: the session fixture stays untouched


def test_clean_synthetic_data_passes_every_check(demo):
    r = integrity.check(txs(demo))
    assert r.ok and r.warnings == []
    assert {c.account for c in r.coverage} == {t.account for t in demo.loaded.transactions}
    assert sum(c.rows for c in r.coverage) == len(demo.loaded.transactions)


def test_row_order_within_a_day_never_causes_a_balance_alarm(demo):
    rows = txs(demo)
    random.Random(1).shuffle(rows)                                 # check() sorts by date only, so days come out shuffled
    assert integrity.check(rows).ok


def test_a_missing_abn_row_breaks_the_balance_chain_at_that_date(demo):
    rows = txs(demo)
    abn = [t for t in rows if t.source == "abn"]
    gone = abn[len(abn) // 2]
    rows.remove(gone)
    found = [f for f in integrity.check(rows).findings if f.check == "balance"]
    assert len(found) == 1 and found[0].level == "warn"
    lo, hi = (date.fromisoformat(x) for x in re.findall(r"\d{4}-\d{2}-\d{2}", found[0].text))
    assert lo <= gone.date <= hi                                   # the flagged range covers the missing row


def test_a_missing_card_statement_leaves_the_bank_payment_unmatched(demo):
    rows = txs(demo)
    card_side = sorted((t for t in rows if t.kind == CARD_PAYMENT and t.source == "amex"), key=lambda t: t.date)
    gone = card_side[len(card_side) // 2]
    rows.remove(gone)
    found = [f for f in integrity.check(rows).findings if f.check == "card"]
    assert len(found) == 1 and "does not show up on the card" in found[0].text and f"€{gone.amount:,.2f}" in found[0].text


def test_a_missing_bank_payment_leaves_the_card_repayment_unmatched(demo):
    rows = txs(demo)
    bank_side = sorted((t for t in rows if t.kind == CARD_PAYMENT and t.source != "amex"), key=lambda t: t.date)
    rows.remove(bank_side[len(bank_side) // 2])
    found = [f for f in integrity.check(rows).findings if f.check == "card"]
    assert len(found) == 1 and "has no bank payment" in found[0].text


def test_the_first_and_last_card_payment_outside_the_shared_window_are_not_flagged(demo):
    rows = txs(demo)
    bank_side = sorted((t for t in rows if t.kind == CARD_PAYMENT and t.source != "amex"), key=lambda t: t.date)
    late = replace(bank_side[-1], date=date(2026, 3, 2), amount=D("-99.00"))      # after the card data ends
    assert integrity.check(rows + [late]).ok


def test_two_months_without_rows_is_a_coverage_note_not_a_warning(demo):
    rows = [t for t in txs(demo) if not (t.account == "EVERYDAY" and t.date.month in (5, 6))]
    rows = [t for t in rows if t.source != "abn"]                  # keep the balance check out of this test
    gaps = [f for f in integrity.check(rows).findings if f.check == "gap"]
    assert gaps and all(f.level == "info" for f in gaps) and any("Everyday" in f.text for f in gaps)


def test_unmapped_accounts_show_only_the_last_four_with_a_hint():
    r = integrity.check([], unmapped={"…1234"})
    assert [f.text for f in r.findings] == ["Account …1234 is not in your env file: add it as ACCOUNT_<NAME>=… so "
                                            "transfers to and from it are recognised."]


def test_the_analysis_carries_the_checks(demo):
    assert demo.analysis.integrity.ok and demo.analysis.integrity.coverage


def test_imports_page_shows_the_checks_and_coverage(demo, tmp_path):
    from fastapi.testclient import TestClient

    from hishob.web.app import create_app
    client = TestClient(create_app(tmp_path / "w.db", demo.dir / "demo.env", rules=lambda: demo.rules), base_url="http://127.0.0.1:8000")
    assert "Integrity checks" not in client.get("/imports").text                  # nothing imported: no section
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    for p in sorted(demo.dir.glob("*.csv")):
        client.post("/imports/upload", content=p.read_bytes(), headers={"X-CSRF-Token": token, "X-Filename": p.name})
    page = client.get("/imports").text
    assert "Integrity checks" in page and "Balances follow on" in page and "TRAVEL_CARD" in page
