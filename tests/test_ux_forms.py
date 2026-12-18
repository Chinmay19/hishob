"""UX findings: the profile form says what each field means; the track dialog can set the category too."""

from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from hishob.accounts import AccountRegistry
from hishob.corrections import classifier_for
from hishob.models import Transaction
from hishob.reclassify import reclassify
from hishob.store import Store
from hishob.web.app import create_app

REG = AccountRegistry({})


def tx(month, amount, name, desc=""):
    return Transaction(date=date(2026, month, 5), amount=D(amount), account="MAIN", source="bunq", counterparty_name=name, description=desc)


ROWS = [tx(m, "-42.50", "Cafe Example", "coffee") for m in (1, 2, 3)] + [tx(m, "3000", "Northwind BV", "salary") for m in (1, 2, 3)]


@pytest.fixture()
def web(tmp_path):
    db = tmp_path / "finance.db"
    with Store(db) as s:
        s.import_file("a.csv", "a", "bunq", list(ROWS), REG)
        reclassify(s, classifier_for(s, [], REG, []))
    env = tmp_path / "x.env"
    env.write_text("")
    client = TestClient(create_app(db, env, rules=lambda: []), base_url="http://127.0.0.1:8000")
    token = client.get("/imports").text.split('name="csrf-token" content="')[1].split('"')[0]
    return client, {"X-CSRF-Token": token}, db


def test_profile_form_names_who_pays_you_and_offers_bank_names(web):
    client, _, _ = web
    page = client.get("/profile").text
    assert '<span id="namelabel">Who pays you</span>' in page and "not yourself" in page
    assert 'id="additem" class="profileform" autocomplete="off"' in page
    assert '<datalist id="payers"><option value="Northwind BV">' in page and '<datalist id="payees"><option value="Cafe Example">' in page


def _row(db, out: bool):
    with Store(db) as s:
        labels = s.labels()
        return next((i, labels[i].label.category) for i, t in s.load_with_ids() if (t.amount < 0) == out and i in labels)


def test_track_dialog_sets_event_and_category_in_one_save(web):
    client, h, db = web
    i, old = _row(db, out=True)
    assert 'id="trcat"' in client.get(f"/category/{old}").text
    out = client.post("/track", json={"txn_ids": [i], "event": "Lisbon trip", "category": "Trip food"}, headers=h)
    assert out.status_code == 200, out.text
    assert any("to Trip food" in line for line in out.json()["lines"])
    with Store(db) as s:
        assert s.labels()[i].label.category == "Trip food" and s.labels()[i].locked
    same = client.post("/track", json={"txn_ids": [i], "event": "Lisbon trip", "category": "trip food"}, headers=h)
    assert len(same.json()["lines"]) == 1                                             # already there: nothing moves


def test_a_failed_track_leaves_the_category_alone(web):
    client, h, db = web
    i, old = _row(db, out=True)
    bad = client.post("/track", json={"txn_ids": [i], "share": "split", "people": 1, "category": "Elsewhere"}, headers=h)
    assert bad.status_code == 422
    with Store(db) as s:
        assert s.labels()[i].label.category == old


def test_a_split_transfer_is_not_recategorised_from_the_dialog(web):
    client, h, db = web
    parts = [{"name": "Coffee", "kind": "spending", "category": "Eating out", "unit": "eur", "value": "2"},
             {"name": "Rest", "kind": "spending", "category": "Other", "unit": "rest"}]
    assert client.post("/splits", json={"name": "Cafe split", "pattern": "cafe example", "parts": parts}, headers=h).status_code == 200
    i, old = _row(db, out=True)
    assert client.post("/track", json={"txn_ids": [i], "category": "Elsewhere"}, headers=h).status_code == 422
    with Store(db) as s:
        assert s.labels()[i].label.category == old


def test_a_rule_that_cannot_split_the_payment_does_not_block_a_category_change(web):
    client, h, db = web
    parts = [{"name": "Big", "kind": "spending", "category": "Eating out", "unit": "eur", "value": "500"},
             {"name": "Rest", "kind": "spending", "category": "Other", "unit": "rest"}]
    assert client.post("/splits", json={"name": "Too big", "pattern": "cafe example", "parts": parts}, headers=h).status_code == 200
    i, _ = _row(db, out=True)
    assert client.post("/track", json={"txn_ids": [i], "category": "Elsewhere"}, headers=h).status_code == 200
