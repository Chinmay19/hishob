"""Split transfers: one payment that is several things (EMI in a foreign currency, a fee, the rest invested).
Synthetic data only."""
import re
import tomllib
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from hishob import events, inbox, profile, splits
from hishob.accounts import AccountRegistry
from hishob.analysis import analyse
from hishob.core.life import Life
from hishob.corrections import classifier_for
from hishob.models import Transaction
from hishob.reclassify import labelled_rows, reclassify
from hishob.store import Store
from hishob.web.app import create_app

REG = AccountRegistry({})
PARTS = [
    {"name": "EMI", "kind": "spending", "category": "Loans & EMI", "unit": "fx", "value": "20000"},
    {"name": "Transfer fee", "kind": "spending", "category": "Bank & card fees", "unit": "pct", "value": "0.5"},
    {"name": "Investing in India", "kind": "investment", "category": "India investments", "unit": "rest"},
]


def tx(month, amount, name, desc=""):
    return Transaction(date=date(2026, month, 5), amount=D(amount), account="MAIN", source="bunq", counterparty_name=name,
                       description=desc)


ROWS = [tx(m, "-1000", "Wise", "to india") for m in (1, 2, 3, 4)] + [tx(m, "3000", "Northwind BV", "salary") for m in (1, 2, 3, 4)]


def rule(rates=((date(2026, 1, 1), D("100")), (date(2026, 3, 1), D("80")))):
    name, pattern, account, currency, parts = splits.validate_rule("Money to India", "wise", "", "inr", PARTS)
    return splits.SplitRule(1, name, pattern, parts, account, currency, tuple(rates))


# ------------------------------------------------------------------ the maths
def test_parts_add_up_exactly_and_the_rate_on_the_payment_date_is_used():
    r = rule()
    jan = r.split(tx(1, "-1000", "Wise"))
    assert [(p.name, p.amount) for p in jan] == [("EMI", D("200.00")), ("Transfer fee", D("5.00")), ("Investing in India", D("795.00"))]
    mar = r.split(tx(3, "-1000", "Wise"))                                 # the rate moved: 20000 / 80
    assert mar[0].amount == D("250.00") and sum(p.amount for p in mar) == D(1000)
    odd = r.split(tx(1, "-999.99", "Wise"))
    assert sum(p.amount for p in odd) == D("999.99")                     # rounding never loses a cent
    assert rule().rate_on(date(2025, 6, 1)) == D(100)                    # before the first rate: the first one


def test_a_payment_too_small_for_the_fixed_parts_is_not_split():
    r = rule()
    with pytest.raises(splits.SplitError, match="more than the payment"):
        r.split(tx(1, "-150", "Wise"))
    small = tx(1, "-150", "Wise")
    assert splits.pieces_for(small, 7, [r], {}) == (None, r)
    assert not r.matches(tx(1, "150", "Wise")) and not r.matches(tx(1, "-150", "Other"))   # money out, matching text only


@pytest.mark.parametrize("parts,currency,msg", [
    ([PARTS[0], PARTS[1]], "INR", "Exactly one part takes the rest"),
    ([PARTS[2], PARTS[2]], "INR", "Exactly one part takes the rest"),
    ([PARTS[0], PARTS[2]], "", "set the currency"),
    ([{**PARTS[1], "value": "100"}, PARTS[2]], "", "between 0 and 100"),
    ([{**PARTS[1], "kind": "income"}, PARTS[2]], "", "counts as spending"),
    ([{**PARTS[0], "unit": "eur", "value": "1.234"}, PARTS[2]], "", "whole cents"),
    ([PARTS[2]], "", "2 to 5 parts"),
])
def test_bad_rules_are_refused(parts, currency, msg):
    with pytest.raises(splits.SplitError, match=msg):
        splits.validate_rule("India", "wise", "", currency, parts)


def test_bad_rates_and_manual_splits_are_refused():
    for day, rate in [("2026-13-01", "95"), ("2026-01-01", "0"), ("2026-01-01", "abc")]:
        with pytest.raises(splits.SplitError):
            splits.validate_rate(day, rate)
    t = tx(1, "-1000", "Wise")
    with pytest.raises(splits.SplitError, match="add up to"):
        splits.validate_manual(t, [{"name": "a", "kind": "spending", "category": "A", "amount": "100"},
                                   {"name": "b", "kind": "investment", "category": "B", "amount": "800"}])
    with pytest.raises(splits.SplitError, match="money going out"):
        splits.validate_manual(tx(1, "1000", "Wise"), [])


# ------------------------------------------------------------------ in the numbers
@pytest.fixture
def db(tmp_path):
    path = tmp_path / "finance.db"
    with Store(path) as s:
        s.import_file("a.csv", "a", "bunq", list(ROWS), REG)
        reclassify(s, classifier_for(s, [], REG, []))
    return path


def rows(s):
    return labelled_rows(s, classifier_for(s, [], REG, []))


def add_rule(s):
    name, pattern, account, currency, parts = splits.validate_rule("Money to India", "wise", "", "INR", PARTS)
    return s.add_split_rule(name, pattern, account, currency, parts, [(date(2026, 1, 1), D("100"))])


def test_a_split_transfer_counts_as_spending_and_investment_and_the_bank_total_is_unchanged(db):
    with Store(db) as s:
        before = analyse([r.tx for r in rows(s)])
        add_rule(s)
        a = analyse([r.tx for r in rows(s)])
    assert a.invested == before.invested + 4 * D("795.00")
    assert a.spending == before.spending - 4 * D("1000") + 4 * D("205.00")
    cats = dict(a.spend_by_category)
    assert cats["Loans & EMI"] == D(800) and cats["Bank & card fees"] == D(20)
    assert "Uncategorised" not in cats                                    # the transfer itself no longer counts whole
    assert a.income == before.income and a.integrity == before.integrity
    assert any(r.merchant == "EMI" for r in a.recurring)                  # the EMI shows up as a fixed cost


def test_investing_target_counts_the_investment_part_and_the_inbox_leaves_split_transfers_alone(db):
    with Store(db) as s:
        assert any(i for i in inbox.build(rows(s)).items if i.merchant == "Wise" or "Wise" in i.sample)
        add_rule(s)
        rs = rows(s)
        assert {inv for _, inv, _ in profile.investing_by_month(rs, None)} == {D("795.00")}
        assert not [i for i in inbox.build(rs).items if set(i.txn_ids) & {r.txn_id for r in rs if r.tx.parts}]
        assert profile.transfer_pairs(rs) == []


def test_a_manual_split_wins_and_can_be_undone_and_a_shared_payment_is_never_split(db, tmp_path):
    with Store(db) as s, Life(tmp_path / "life.db") as life:
        add_rule(s)
        jan = next(r for r in rows(s) if r.tx.parts and r.tx.date.month == 1)
        manual = splits.validate_manual(jan.tx, [{"name": "EMI", "kind": "spending", "category": "Loans & EMI", "amount": "210"},
                                                 {"name": "Investing in India", "kind": "investment", "category": "India investments", "amount": "790"}])
        s.set_manual_split(jan.txn_id, manual)
        assert [p.amount for p in next(r for r in rows(s) if r.txn_id == jan.txn_id).tx.parts] == [D(210), D(790)]
        s.set_manual_split(jan.txn_id, None)
        assert next(r for r in rows(s) if r.txn_id == jan.txn_id).tx.parts[0].amount == D("200.00")
        events.track(s, life, [jan.txn_id], share=events.Share("split", 2))
        assert next(r for r in rows(s) if r.txn_id == jan.txn_id).tx.parts is None


# ------------------------------------------------------------------ web
@pytest.fixture
def web(db, tmp_path):
    env = tmp_path / "x.env"
    env.write_text("")
    client = TestClient(create_app(db, env, rules=lambda: []), base_url="http://127.0.0.1:8000")
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    return client, {"X-CSRF-Token": token}


def test_web_split_rule_rates_adjust_category_page_export_and_delete(web, db):
    client, h = web
    body = {"name": "Money to India", "pattern": "wise", "currency": "INR", "rate": "100", "rate_from": "2026-01-01", "parts": PARTS}
    assert client.post("/splits", json={**body, "rate": ""}, headers=h).status_code == 422       # an INR part needs a rate
    assert client.post("/splits", json=body, headers=h).status_code == 200
    page = client.get("/profile").text
    assert "<strong>Money to India</strong>" in page and "from 2026-01-01: 100 INR = €1" in page and page.count('data-adjust="') == 4

    assert client.post("/splits/1/rates", json={"rate": "80", "rate_from": "2026-03-01"}, headers=h).status_code == 200
    emi = client.get("/category/Loans%20%26%20EMI").text
    assert "€250.00" in emi and "€200.00" in emi and "part of -€1,000.00" in emi
    assert emi.count("split transfer</a>") == 4 and 'class="link chg"' not in emi          # change splits on the profile
    assert "Loans &amp; EMI <small>4 transactions · -€900.00" in re.sub(r"\s+", " ", emi.split("</h1>")[0].split("</span>")[-1])

    with Store(db) as s:
        jan = min(i for i, t in s.load_with_ids() if t.counterparty_name == "Wise")
    bad = client.post(f"/splits/txn/{jan}", json={"parts": [{"name": "EMI", "kind": "spending", "category": "Loans & EMI", "amount": "1"},
                                                          {"name": "Rest", "kind": "investment", "category": "X", "amount": "1"}]}, headers=h)
    assert bad.status_code == 422 and "add up to" in bad.json()["detail"]
    good = [{"name": "EMI", "kind": "spending", "category": "Loans & EMI", "amount": "210"},
            {"name": "Investing in India", "kind": "investment", "category": "India investments", "amount": "790"}]
    assert client.post(f"/splits/txn/{jan}", json={"parts": good}, headers=h).status_code == 200
    assert "set by hand" in client.get("/profile").text

    exported = tomllib.loads(client.get("/profile.toml").text)
    assert exported["split"][0]["currency"] == "INR" and len(exported["split"][0]["part"]) == 3
    assert client.post("/splits/1/delete", json={}, headers=h).status_code == 200
    assert "<strong>Money to India</strong>" not in client.get("/profile").text
    assert client.post("/splits", json=body).status_code == 403                                   # CSRF


def test_odd_numbers_are_refused_not_crashing_and_counts_stay_per_bank_transaction(db):
    for rate in ("0.00000001", "1e30", "NaN"):
        with pytest.raises(splits.SplitError):
            splits.validate_rate("2026-01-01", rate)
    with pytest.raises(splits.SplitError):
        splits.validate_manual(tx(1, "-1000", "Wise"), [{"name": "a", "kind": "spending", "category": "A", "amount": "1e30"},
                                                        {"name": "b", "kind": "spending", "category": "B", "amount": "1"}])
    tiny = splits.SplitRule(1, "x", "wise", splits.validate_parts(PARTS, "INR"), "", "INR", ((date(2026, 1, 1), D("1E-30")),))
    assert splits.pieces_for(tx(1, "-1000", "Wise"), 1, [tiny], {}) == (None, tiny)       # a stored odd rate: no crash
    with Store(db) as s:
        before = analyse([r.tx for r in rows(s)]).n_transactions
        add_rule(s)
        assert analyse([r.tx for r in rows(s)]).n_transactions == before
        txs = [r.tx for r in rows(s)]
        txs[0].repayment = True
        assert analyse(txs).n_transactions == before - 1                                      # a repayment is not counted


def test_deleting_a_rule_resets_its_hand_set_splits_and_a_later_rule_gets_its_turn(web, db):
    client, h = web
    body = {"name": "Money to India", "pattern": "wise", "currency": "INR", "rate": "100", "rate_from": "2026-01-01", "parts": PARTS}
    assert client.post("/splits", json=body, headers=h).status_code == 200
    with Store(db) as s:
        jan = min(i for i, t in s.load_with_ids() if t.counterparty_name == "Wise")
    good = [{"name": "EMI", "kind": "spending", "category": "Loans & EMI", "amount": "210"},
            {"name": "Investing in India", "kind": "investment", "category": "India investments", "amount": "790"}]
    assert client.post(f"/splits/txn/{jan}", json={"parts": good}, headers=h).status_code == 200
    out = client.post("/splits/1/delete", json={}, headers=h).json()
    assert "1 adjusted by hand reset too" in out["lines"][0]
    with Store(db) as s:
        assert s.manual_splits() == {}
    bad = {**body, "parts": [{**PARTS[0], "name": 7}, PARTS[2]]}
    assert client.post("/splits", json=bad, headers=h).status_code == 422                       # not text: refused, no 500

    big = splits.SplitRule(1, "big", "wise", splits.validate_parts([{**PARTS[0], "unit": "eur", "value": "5000"}, PARTS[2]], ""))
    fits = splits.SplitRule(2, "fits", "wise", splits.validate_parts([{**PARTS[0], "unit": "eur", "value": "100"}, PARTS[2]], ""))
    pieces, used = splits.pieces_for(tx(1, "-1000", "Wise"), 1, [big, fits], {})
    assert used is fits and pieces[0].amount == D(100)
